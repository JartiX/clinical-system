"""Сопоставление ручного разделения с предложением, без принятия решений за эксперта."""

from dataclasses import dataclass

from .point_splitting import _COMMENT, _GRADE_LETTERS, embedded_points, split_comment


def _text(value):
    return " ".join(value.split())


def _comment(value):
    return _text(_COMMENT.sub("", value.strip(), count=1) if _COMMENT.match(value.strip()) else value)


def _same_point(expected, current):
    return (
        all(expected.get(k) == current.get(k) for k in ("page", "section_no", "section", "udd", "continues"))
        and expected["uur"].translate(_GRADE_LETTERS) == current["uur"].translate(_GRADE_LETTERS)
        and _text(expected["text"]) == _text(current["text"])
        and _comment(expected["comment"]) == _comment(current["comment"])
    )


@dataclass(frozen=True)
class ManualSplit:
    parent: str
    plan: dict
    children: dict[int, str]

    @property
    def complete(self):
        return len(self.children) == len(self.plan["items"])

    @property
    def ids(self):
        return list(self.children.values())

    def affected(self, after):
        """Привязать независимую правку к полю, в котором теперь находится исходный текст."""
        changes = []
        if not after or len(self.plan["items"]) != len(after["items"]):
            raise ValueError("После правки границы пунктов изменились. Сверьте черновик.")
        if self.plan["remaining"] != after["remaining"]:
            changes.append((self.parent, "comment", self.plan["remaining"], after["remaining"]))
        for index, (prior, following) in enumerate(zip(self.plan["items"], after["items"], strict=True)):
            if (prior["uur"], prior["udd"]) != (following["uur"], following["udd"]):
                raise ValueError("Правка затрагивает уровни вынесенной рекомендации. Сверьте их в редакторе.")
            for field in ("text", "comment"):
                if prior[field] != following[field]:
                    changes.append((self.children[index], field, prior[field], following[field]))
        return changes


def manual_split(original, working, parent, pages=None):
    """Проверить и порядок, и каждый текст, и остаток исходного комментария."""
    expected = next((p for p in original if p["id"] == parent), None)
    if not expected or not (plan := split_comment(expected, pages)):
        return None
    pos = next((i for i, p in enumerate(working) if p["id"] == parent), None)
    if pos is None:
        return None
    current = working[pos]
    if current["comment"] == expected["comment"] or any(
        current[k] != expected[k] for k in ("section", "section_no", "page")
    ):
        return None
    known = {item["id"] for item in original}
    matches = {}
    for item in working[pos + 1:]:
        if item["id"] in known:
            break
        indices = [i for i, point in enumerate(plan["items"]) if _same_point(point, item)]
        if not indices:
            continue
        if len(indices) != 1 or (matches and indices[0] <= max(matches)):
            return None
        matches[indices[0]] = item["id"]
    if not matches:
        return None
    result = ManualSplit(parent, plan, matches)
    tail = plan["remaining"]
    if not result.complete:
        tail = expected["comment"]
        parts = embedded_points(tail)
        for index in reversed(matches):
            part = parts[index]
            tail = tail[:part["start"]].rstrip() + "\n" + tail[part["end"]:].lstrip()
    if _text(tail) != _text(current["comment"]):
        return None
    return result


def _copy_comment_style(current, previous, following):
    # Редактор хранит текст без подписи «Комментарий», если её отделили в форме.
    if current == previous:
        return following
    if _COMMENT.match(previous) and not _COMMENT.match(current):
        previous = _COMMENT.sub("", previous, count=1)
        following = _COMMENT.sub("", following, count=1)
    if current == previous:
        return following
    raise ValueError("Текст изменён вручную. Сверьте формулировку в редакторе.")


def apply_moved_edit(doc, original, changed, row, pages):
    """Обновить только сдвинутый фрагмент при точном соответствии всех оснований."""
    if row["kind"] != "edit" or row["field"] != "comment":
        return None
    current = doc.model_dump(mode="json")["items"]
    manual = manual_split(original["items"], current, row["id"], pages)
    if not manual or not manual.complete:
        return None
    after = next(i for i in changed["items"] if i["id"] == row["id"])
    edits = manual.affected(split_comment(after, pages))
    points = {p.id: p for p in doc.items}
    updates = []
    for key, field, before, replacement in edits:
        point = points[key]
        previous = getattr(point, field)
        if field == "comment":
            replacement = _copy_comment_style(previous, before, replacement)
        elif previous != before:
            raise ValueError("Текст изменён вручную. Сверьте его в редакторе.")
        updates.append((point, field, replacement))
    for point, field, replacement in updates:
        setattr(point, field, replacement)
    return {p.id for p, _, _ in updates}


def annotate_splits(check, issues, working, projected):
    """Отражать точное совпадение с сохранённым черновиком без фиктивного решения врача."""
    current = {i["id"]: i for i in working}
    by_id = {i["id"]: i for i in projected}
    for split in (r for r in issues if r["kind"] == "split" and (r["decision"] or {}).get("action") != "apply"):
        key = split["id"]
        pages = check.progress.get("split_pages", {}).get(key)
        match = manual_split(projected, working, key, pages)
        if match:
            split["manual_ids"] = match.ids
            split["manual_complete"] = match.complete
            split["manual_items"] = match.children
            split["modified"] = True
            if match.complete:
                split["split"] = match.plan
                if not split["decision"]:
                    split["observation"] = {"reason": "manual_split", "point": key}
                _resolved_markers(issues, match, by_id[key], pages)
            continue
        if split["decision"]:
            continue
        if key not in current or key not in by_id:
            split["modified"] = True
            continue
        if current[key]["comment"] != by_id[key]["comment"]:
            split["modified"] = True
            continue
        if updated := split_comment(current[key], pages):
            split["split"] = updated
        else:
            split["modified"] = True


def _resolved_markers(issues, match, original, pages):
    """Не просить повторно принимать замену, полностью исчезающую при разделении."""
    for issue in issues:
        if (
            issue.get("decision") or issue.get("observation") or issue["kind"] != "edit"
            or issue.get("id") != match.parent or issue["field"] != "comment"
        ):
            continue
        comment = original["comment"]
        if not issue["before"] or comment.count(issue["before"]) != 1:
            continue
        updated = {**original, "comment": comment.replace(issue["before"], issue["after"], 1)}
        try:
            changes = match.affected(split_comment(updated, pages))
        except ValueError:
            continue
        if not changes:
            issue["observation"] = {"reason": "included", "point": match.parent, "related": []}
        elif len(changes) == 1:
            issue["draft_point"] = changes[0][0]
