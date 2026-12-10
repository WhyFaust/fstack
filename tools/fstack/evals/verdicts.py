"""Правила рекомендации: нарушение контракта не компенсируется скоростью."""
from collections import Counter
import math


def measured_value(run, metric):
    if metric == "seconds":
        value = run.get("elapsed_seconds")
        return value if type(value) in (int, float) and math.isfinite(value) and value > 0 else None
    usage = run.get("usage", {})
    threads = {run.get("thread_id"), *run.get("agent_threads", {})}
    for entry in run.get("items", ()):
        item = entry.get("item", {})
        if item.get("type") == "subAgentActivity" and item.get("kind") == "started":
            threads.add(item.get("agentThreadId"))
    if None in threads or not threads <= usage.keys():
        return None
    totals = [(observed or {}).get("total", {}).get("totalTokens") for observed in usage.values()]
    return sum(totals) if all(type(value) is int and value > 0 for value in totals) else None


def compare_efficiency(plan, cases, attempts, left, right, quality_losses):
    objective = plan["efficiency"]
    metric, minimum = objective["metric"], objective["minimum_percent"]
    samples = []
    wins, increases = Counter(), Counter()
    degraded = False
    for case in plan["cases"]:
        for repeat in range(plan["repetitions"]):
            baseline, candidate = [measured_value(attempts[case, repeat, variant], metric)
                                   for variant in (left, right)]
            percent = None if baseline is None or candidate is None else 100 * (baseline - candidate) / baseline
            samples.append({"case": case, "repeat": repeat, "baseline": baseline,
                            "candidate": candidate, "saving_percent": percent})
            if percent is not None:
                if percent >= minimum:
                    wins[case] += 1
                if candidate > baseline:
                    increases[case] += 1
                degraded |= percent <= -minimum
    repeated = {case for case, count in wins.items() if count > plan["repetitions"] / 2}
    repeated_increases = sorted(case for case, count in increases.items() if count > plan["repetitions"] / 2)
    if quality_losses or degraded or repeated_increases:
        decision, reason = "revise", "Обнаружено ухудшение качества или расхода"
    elif any(sample["saving_percent"] is None for sample in samples):
        decision, reason = "inconclusive", "Для расхода отсутствуют измерения"
    elif len(repeated) >= 2 and any(cases[case]["split"] == "holdout" for case in repeated):
        decision, reason = "accept", "Расход повторяемо снизился при сохранении проверенного качества"
    elif not wins:
        decision, reason = "reject", "Ни один замер не достиг порога экономии"
    else:
        decision, reason = "inconclusive", "Экономия недостаточно повторяется на контрольных задачах"
    return decision, reason, {**objective, "samples": samples, "repeated_wins": sorted(repeated),
                               "repeated_increases": repeated_increases}


def compare(plan, cases, results, judgments, left, right, calibrated, stale):
    attempts = {(r["case"], r["repeat"], r["variant"]): r for r in results}
    assessment = {(j["case"], j["repeat"]): j for j in judgments
                  if j.get("comparator") == left and j.get("candidate") == right}
    regressions, gains, wins, losses = [], [], [], []
    incomplete = False
    unknown = False
    unresolved = False
    for case in plan["cases"]:
        for repeat in range(plan["repetitions"]):
            a, b = (attempts[case, repeat, variant] for variant in (left, right))
            key = f"{case}/{repeat + 1}"
            before, after = a.get("check", {}).get("status"), b.get("check", {}).get("status")
            unresolved = unresolved or after == "fail"
            if a["status"] != "completed" or b["status"] != "completed" or before not in {"pass", "fail"} or after not in {"pass", "fail"}:
                incomplete = True
            if before == "pass" and after == "fail": regressions.append(key)
            if before == "fail" and after == "pass": gains.append(key)
            judge = assessment.get((case, repeat), {})
            if not calibrated or judge.get("status") != "completed" or not judge.get("fresh"):
                unknown = True
                continue
            verdict, labels = judge["verdict"], judge["labels"]
            al, bl = (next(label for label, variant in labels.items() if variant == v) for v in (left, right))
            for criterion in verdict["criteria"]:
                if criterion[al] == "pass" and criterion[bl] == "fail": regressions.append(key)
                if criterion[bl] == "fail": unresolved = True
                if "unknown" in (criterion[al], criterion[bl]): unknown = True
            winner = labels.get(verdict["winner"])
            if winner == right: wins.append(case)
            if winner == left: losses.append(case)
            if verdict["winner"] == "unknown": unknown = True
    repeated = {c for c, count in Counter(wins).items() if count > plan["repetitions"] / 2}
    holdout_win = any(c in cases and cases[c]["split"] == "holdout" for c in repeated)
    groups = {cases[c]["split"] for c in plan["cases"] if c in cases}
    coverage = plan["repetitions"] >= 3 and {"holdout", "control"} <= groups
    efficiency = None
    if stale:
        decision, reason = "inconclusive", "Входы или артефакты изменились"
    elif regressions:
        decision, reason = "revise", "Нарушен проверяемый контракт"
    elif unresolved:
        decision, reason = "revise", "Не пройдена обязательная проверка результата"
    elif incomplete or unknown or not calibrated or not coverage:
        decision, reason = "inconclusive", "Неполные прогоны, оценка, калибровка или покрытие"
    elif plan.get("efficiency"):
        decision, reason, efficiency = compare_efficiency(plan, cases, attempts, left, right, losses)
    elif holdout_win and len(repeated) >= 2 and not losses:
        decision, reason = "accept", "Повторяемый выигрыш в проверенной области без обнаруженной регрессии"
    elif not gains and not wins:
        decision, reason = "reject", "Преимущество изменения в этом эксперименте не обнаружено"
    else:
        decision, reason = "inconclusive", "Выигрыш недостаточно повторяется либо оценки расходятся"
    return {"comparator": left, "variant": right, "decision": decision, "reason": reason,
            "regressions": sorted(set(regressions)), "improvements": gains,
            "quality_wins": len(wins), "quality_losses": len(losses), "repeated_wins": sorted(repeated),
            **({"efficiency": efficiency} if efficiency else {})}
