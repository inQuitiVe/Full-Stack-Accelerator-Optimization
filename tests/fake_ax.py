"""Stand-ins for Ax and BoTorch that record what the exploration loop sends them.

They do not optimize: every generator returns the next entry of `proposals`. The loop with the
real libraries is tested in test_bo_engine.RealLibraries, where they are installed.
"""
import types


class Recorder:
    def __init__(self, proposals):
        self.proposals = iter(proposals)
        self.objectives = None      # {name: ObjectiveProperties}
        self.completed = {}         # trial number: raw data
        self.failed = []            # trial numbers
        self.generators = []        # one entry per proposal
        self.pending = []           # designs without data that the generator was told about, per proposal
        self.hypervolume = lambda: 0.5

    def modules(self):
        recorder = self

        class Model:
            def __init__(self, kind):
                self.kind = kind

            def gen(self, n, pending_observations=None):
                recorder.generators.append(self.kind)
                recorder.pending.append(pending_observations)
                return types.SimpleNamespace(arms=[types.SimpleNamespace(parameters=dict(next(recorder.proposals)))])

        class Models:
            SOBOL = staticmethod(lambda **kw: Model("sobol"))
            BOTORCH_MODULAR = staticmethod(lambda **kw: Model("botorch"))

        class ObjectiveProperties:
            def __init__(self, minimize, threshold):
                self.minimize, self.threshold = minimize, threshold

        class AxClient:
            def __init__(self, **kw):
                self.experiment = types.SimpleNamespace(fetch_data=lambda: None)
                self.trials = 0

            def create_experiment(self, parameters, objectives):
                recorder.objectives = objectives

            def attach_trial(self, parameters):
                self.trials += 1
                return parameters, self.trials - 1

            def log_trial_failure(self, trial):
                recorder.failed.append(trial)

            def complete_trial(self, trial, raw_data):
                recorder.completed[trial] = raw_data

        def module(name, **attributes):
            m = types.ModuleType(name)
            m.__path__ = []
            m.__dict__.update(attributes)
            return m

        return {
            "ax": module("ax"),
            "ax.core": module("ax.core"),
            "ax.core.observation": module("ax.core.observation", ObservationFeatures=lambda parameters: parameters),
            "ax.modelbridge": module("ax.modelbridge", Models=Models),
            "ax.modelbridge.modelbridge_utils": module(
                "ax.modelbridge.modelbridge_utils", observed_hypervolume=lambda model: recorder.hypervolume()),
            "ax.service": module("ax.service"),
            "ax.service.ax_client": module("ax.service.ax_client", AxClient=AxClient,
                                           ObjectiveProperties=ObjectiveProperties),
            "tqdm": module("tqdm", tqdm=lambda items, **kw: items),
            "torch": module("torch", device=lambda name: name),
            "dse_framework.utils": module("dse_framework.utils", set_seed=lambda seed: None),
        }
