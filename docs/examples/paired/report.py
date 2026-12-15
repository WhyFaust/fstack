"""Сверяет полные серии без модели и выводит обезличенные замеры в CSV."""
import argparse
import csv
import math
import sys
from pathlib import Path

from measure import MUTATIONS, TASK_DIGEST, corpus, grade, read, schedule


def rows(directory, codex, seen, plan):
    for key, task, arm in schedule():
        run = directory / key
        client = read(run / "client.json")
        observed = read(run / "observed.json")
        thread = client["thread_id"]
        actual = client["resolved"]
        if not thread or thread in seen or observed["threads"] != [thread] or set(client["usage"]) != {thread}:
            raise ValueError(f"{run}: повтор или чужой счётчик")
        seen.add(thread)
        if (client["status"] != "completed" or client["turn"]["status"] != "completed"
                or client["turn"]["error"] or client["errors"] or client["reroutes"] or client.get("reported_blocker")):
            raise ValueError(f"{run}: ход не завершён или перенаправлен")
        if (observed["hook"] is not (arm == "fstack") or actual["serviceTier"] is not None
                or actual["sandbox"]["networkAccess"] is not False or actual["sandbox"]["type"] != "workspaceWrite"
                or actual["approvalPolicy"] != "never" or actual["model"] != plan["model"]
                or actual["reasoningEffort"] != plan["effort"]):
            raise ValueError(f"{run}: неверная модель, профиль или права")
        usage = client["usage"][thread]["total"]
        counters = (observed["calls"], observed["commands"], usage["totalTokens"], usage["inputTokens"],
                    usage["cachedInputTokens"], usage["outputTokens"])
        if (not 0 < client["elapsed_seconds"] < math.inf or any(type(n) is not int or n < 0 for n in counters)
                or usage["totalTokens"] != usage["inputTokens"] + usage["outputTokens"]
                or not 0 <= usage["cachedInputTokens"] <= usage["inputTokens"] or usage["outputTokens"] <= 0):
            raise ValueError(f"{run}: неполный счётчик")
        artifact = run / "artifact"
        digest = corpus.digest(corpus.snapshot(artifact))
        score = grade(codex, artifact, task, probe=True)
        probe = score.pop("probe", None)
        if score != read(run / "score.json"):
            raise ValueError(f"{run}: оценка изменилась")
        checks = len(MUTATIONS) if task == "tests" else 8
        if "problem" not in score and score["passed"] + len(score["missed"]) != checks:
            raise ValueError(f"{run}: неверное число проверок")
        yield dict(revision=plan["revision"][:7], pair=key.split("-")[0], task=task, arm=arm,
                   passed=score["passed"], checks=checks, total_tokens=usage["totalTokens"],
                   input_tokens=usage["inputTokens"], cached_input_tokens=usage["cachedInputTokens"],
                   output_tokens=usage["outputTokens"], seconds=client["elapsed_seconds"],
                   calls=observed["calls"], commands=observed["commands"], artifact_sha256=digest,
                   probe_passed=int(probe) if probe is not None else "")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", required=True)
    parser.add_argument("series", nargs="+", type=Path)
    args = parser.parse_args()
    records, seen = [], set()
    baseline = None
    for directory in args.series:
        plan = read(directory / "plan.json")
        if not all((directory / key / "score.json").is_file() for key, *_ in schedule()):
            raise ValueError(f"{directory}: неполная серия")
        settings = {k: v for k, v in plan.items() if k not in ("revision", "binary", "source")}
        if (plan["order"] != [key for key, *_ in schedule()] or plan["tasks"] != TASK_DIGEST
                or (baseline is not None and settings != baseline)):
            raise ValueError(f"{directory}: условия серий различаются")
        baseline = settings
        records.extend(rows(directory, args.codex, seen, plan))
    writer = csv.DictWriter(sys.stdout, fieldnames=list(records[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)


if __name__ == "__main__":
    main()
