"""Offline walkthrough of the real result ledger using synthetic numbers."""
from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
import json

from agent.analysis.result_ledger import check_result_ledger


def run(root):
    folder = root / "结果"
    folder.mkdir()
    source = folder / "model.csv"
    source.write_bytes(b"term,hr,lower,upper,p,n,events\nx,1.20,1.10,1.30,0.01,1000,50\n")
    values = {
        role: dict(source_id="S1", row_key={"term": "x"}, column=column,
                   value=value, tolerance=0)
        for role, column, value in [
            ("estimate", "hr", 1.02), ("lower", "lower", 1.1),
            ("upper", "upper", 1.3), ("p", "p", 0.01),
            ("n", "n", 1000), ("events", "events", 50)]
    }
    ledger = dict(version=1, producer_context_ids=["author"], claims=[],
                  sources=[dict(id="S1", path=source.relative_to(root).as_posix(),
                                sha256=sha256(source.read_bytes()).hexdigest(),
                                data_level="aggregate")],
                  results=[dict(id="R1", model_id="M1", estimand="synthetic association",
                                unit="hazard_ratio", population_id="P1",
                                kind="hr", values=values)])

    def verify():
        (folder / "结果数字账本.json").write_text(json.dumps(ledger), encoding="utf-8")
        return check_result_ledger(root)

    print("SOURCE   model.csv | term=x | hr=1.20 | synthetic data")
    try:
        verify()
    except ValueError as exc:
        if "源单元格不一致" not in str(exc):
            raise
        print("BLOCKED  Ledger reports 1.02. The source cell says 1.20.")
    else:
        raise RuntimeError("The incorrect number passed validation.")

    # Simulate an author correcting the entry after checking the source.
    values["estimate"]["value"] = 1.20
    result = verify()
    print("RECHECK  Corrected entry 1.20 |", result["status"])
    print("REVIEW   Scientific interpretation:", result["semantic_review"])
    if (result["status"] != "MECHANICALLY_VALID" or result["scientific_acceptance"]
            or result["semantic_review"] != "PENDING"):
        raise RuntimeError("Unexpected review state.")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        run(Path(tmp))
