"""What the browser tests need, in one go: a small run to show, and a small study with two plans to compare."""

from pathlib import Path

from resilink.experiments.runner import run_experiment
from resilink.io.paths import load_experiment
from resilink.studies import service
from resilink.studies.files import read_answer
from resilink.studies.model import keep_study
from resilink.synthetic import ensure_synthetic_release

HERE = Path(__file__).parent

if __name__ == "__main__":
    ensure_synthetic_release()
    run_experiment(load_experiment(HERE / "run.yaml"))
    study = keep_study(HERE / "study.yaml", replace_existing=True)
    service.compute(study)
    service.add_answer(study, read_answer(HERE / "plan.csv").answer, title="By a colleague")
