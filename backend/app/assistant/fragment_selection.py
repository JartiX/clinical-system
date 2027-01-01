"""Подбирает фрагменты с возможной связью для дополнительной сверки."""

import re
from collections import Counter, defaultdict
from itertools import combinations

MAX_BATCHES = 3
MAX_FRAGMENTS = 12
MAX_CHARS = 14000
_MAX_WORDS = 12

_WORD = re.compile(r"[^\W\d_]{4,}")
_NEGATION = re.compile(r"\b(?:не|нет|без|отрицает)\b")
_NUMBER = re.compile(r"(?<!\w)\d+(?:[.,]\d+)?")


def _words(texts):
    """Редкие общие слова дают ориентиры и для реплик без извлечённых фактов."""
    words = [set(_WORD.findall(text)) for text in texts]
    counts = Counter(word for row in words for word in row)
    selected = [
        set(sorted(
            (word for word in row if counts[word] > 1),
            key=lambda word: (counts[word], -len(word), word),
        )[:_MAX_WORDS])
        for row in words
    ]
    return selected, counts


def _indexed_pairs(postings, rows, sizes, add_pair, *, structured=False):
    """Сравниваем соседей и опорные записи в каждом списке упоминаний."""
    for indices in postings.values():
        if len(indices) < 2:
            continue
        anchors = {indices[0], indices[-1], min(indices, key=sizes.__getitem__)}
        if structured:
            # Редкий приём может оказаться в середине длинной серии назначений.
            representatives = {}
            for index in indices:
                row = rows[index]
                for intent in row["intents"]:
                    previous = representatives.get(intent)
                    if previous is None or sizes[index] < sizes[previous]:
                        representatives[intent] = index
            anchors.update(representatives.values())

        previous_document = None
        for position, index in enumerate(indices):
            if position:
                previous = indices[position - 1]
                add_pair(previous, index)
                if rows[previous]["doc_id"] != rows[index]["doc_id"]:
                    previous_document = previous
            if previous_document is not None:
                add_pair(previous_document, index)
            for anchor in anchors:
                add_pair(anchor, index)


def _pair_scores(rows, sizes):
    texts = [row["text"].casefold().replace("ё", "е") for row in rows]
    words, counts = _words(texts)
    common = max(8, len(rows) // 2)
    numbers = [set(_NUMBER.findall(text)) for text in texts]
    negations = [bool(_NEGATION.search(text)) for text in texts]
    topics = defaultdict(list)
    word_postings = defaultdict(list)
    for index, row in enumerate(rows):
        for topic in row["topics"]:
            topics[topic].append(index)
        for word in words[index]:
            word_postings[word].append(index)

    scores = {}

    def add_pair(left, right):
        if left == right or sizes[left] + sizes[right] > MAX_CHARS:
            return
        pair = min(left, right), max(left, right)
        if pair in scores:
            return
        a, b = rows[left], rows[right]
        shared_topics = len(a["topics"] & b["topics"])
        shared_words = words[left] & words[right]
        if shared_topics:
            score = 44 + 4 * min(shared_topics, 3)
        elif shared_words:
            score = 8 + min(12, sum(2 if counts[word] <= common else 1 for word in shared_words))
        else:
            score = 2 if a["doc_id"] == b["doc_id"] and abs(a["ordinal"] - b["ordinal"]) == 1 else 0
            scores[pair] = score
            return

        plan_and_actual = (
            "prescription" in a["intents"] and "actual" in b["intents"]
            or "actual" in a["intents"] and "prescription" in b["intents"]
        )
        if plan_and_actual:
            score += 12
        if a["doc_id"] != b["doc_id"]:
            score += 5
        if a["date"] is not None and b["date"] is not None and a["date"] != b["date"]:
            score += 8
        if a["type"] != b["type"]:
            score += 2
        if negations[left] != negations[right] or (
            numbers[left] and numbers[right] and numbers[left] != numbers[right]
        ):
            score += 6
        scores[pair] = score

    _indexed_pairs(topics, rows, sizes, add_pair, structured=True)
    _indexed_pairs(word_postings, rows, sizes, add_pair)

    shortest = min(range(len(rows)), key=sizes.__getitem__)
    for index in range(len(rows)):
        if index:
            add_pair(index - 1, index)
        add_pair(shortest, index)
    return scores


def batches(rows: list[dict]) -> list[list[dict]]:
    """Возвращает ограниченные группы исходных записей в порядке карты."""
    unique = {}
    for row in rows:
        unique.setdefault(row["fragment_id"], row)
    rows = list(unique.values())
    if len(rows) < 2:
        return []

    sizes = [len(row["text"]) for row in rows]
    scores = _pair_scores(rows, sizes)
    links = defaultdict(list)
    for (left, right), score in scores.items():
        if score:
            links[left].append((right, score))
            links[right].append((left, score))

    groups = []
    used = set()
    used_pairs = set()

    def seed_priority(pair):
        left, right = pair
        first_date, second_date = rows[left]["date"], rows[right]["date"]
        days = abs((first_date - second_date).days) if first_date and second_date else 0
        score = scores[pair]
        return score - 18 * ((left in used) + (right in used)), score, days, right - left, -left

    for _ in range(MAX_BATCHES):
        seed = max(
            (pair for pair in scores if pair not in used_pairs),
            key=seed_priority,
            default=None,
        )
        if seed is None:
            break
        selected = set(seed)
        document_ids = {rows[index]["doc_id"] for index in selected}
        dates = {rows[index]["date"] for index in selected} | {None}
        size = sizes[seed[0]] + sizes[seed[1]]
        candidates = {}

        def include_links(index, seed=seed, candidates=candidates):
            for neighbor, score in links[index]:
                # Для пояснения цитаты берём непосредственного соседа, а для
                # дальнейшего поиска — записи, связанные общим фактом или текстом.
                if score > 2 or index in seed:
                    candidates[neighbor] = max(score, candidates.get(neighbor, 0))

        include_links(seed[0])
        include_links(seed[1])
        while len(selected) < MAX_FRAGMENTS:
            candidate = max(
                (
                    index for index in candidates
                    if index not in selected and sizes[index] + size <= MAX_CHARS
                    and all((min(other, index), max(other, index)) not in used_pairs for other in selected)
                ),
                key=lambda index: (
                    candidates[index] - 18 * (index in used),
                    rows[index]["doc_id"] not in document_ids,
                    rows[index]["date"] not in dates,
                    -index,
                ),
                default=None,
            )
            if candidate is None:
                break
            selected.add(candidate)
            document_ids.add(rows[candidate]["doc_id"])
            dates.add(rows[candidate]["date"])
            size += sizes[candidate]
            include_links(candidate)

        ordered = sorted(selected)
        used.update(ordered)
        used_pairs.update(combinations(ordered, 2))
        groups.append([rows[index] for index in ordered])
    return groups
