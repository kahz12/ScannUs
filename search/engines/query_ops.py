"""
search/engines/query_ops.py — Query tokenisation and ``OR`` expansion.

Tavily and Exa have no ``OR`` operator, and DuckDuckGo handles multi-branch
queries unpredictably. Expanding ``OR`` (and ``|``) into separate searches lets
every search engine cover each alternative consistently — both inside the AI
Query Planner and in direct CLI/TUI searches (such as phone footprint dorks).
"""

MAX_OR_SEARCHES = 3       # separate searches one query with OR may run
OR_EXPANSION_LIMIT = 20   # alternatives kept while expanding nested groups


def query_tokens(query: str) -> list[str]:
    """
    Splits a search query into terms, parentheses and ``OR`` markers.

    A quoted phrase stays one term together with any prefix attached to it
    (``intitle:"a b"``, ``-"a b"``), so an ``OR`` inside quotes is plain text.
    ``|`` counts as ``OR``; a lowercase ``or`` is an ordinary word, as on web
    search engines. An unclosed quote runs to the end of the query.
    """
    tokens: list[str] = []
    i, n = 0, len(query)
    while i < n:
        ch = query[i]
        if ch.isspace():
            i += 1
        elif ch in "()|":
            tokens.append("OR" if ch == "|" else ch)
            i += 1
        else:
            start = i
            while i < n and not query[i].isspace() and query[i] not in "()|":
                if query[i] == '"':
                    close = query.find('"', i + 1)
                    i = n if close < 0 else close + 1
                else:
                    i += 1
            tokens.append(query[start:i])
    return tokens


def _split_top_level_site_or(tokens: list[str]) -> list[str] | None:
    """
    Splits top-level ``OR`` clauses when two or more branches are scoped to
    distinct ``site:`` domains without surrounding parentheses (e.g.
    ``site:github.com "foo" OR site:x.com "foo"``). Single-token ``OR``
    precedence would otherwise cross-multiply the ``site:`` filters into
    unsatisfiable multi-domain queries.
    """
    clauses: list[list[str]] = [[]]
    depth = 0
    for tok in tokens:
        if tok == "(":
            depth += 1
            clauses[-1].append(tok)
        elif tok == ")":
            depth = max(0, depth - 1)
            clauses[-1].append(tok)
        elif tok == "OR" and depth == 0:
            clauses.append([])
        else:
            clauses[-1].append(tok)
    non_empty = [c for c in clauses if c]
    if len(non_empty) < 2:
        return None
    site_clauses = sum(
        1 for c in non_empty if any(t.lower().startswith("site:") for t in c)
    )
    if site_clauses < 2 or not any(len(c) > 1 for c in non_empty):
        return None
    expanded: list[str] = []
    for clause in non_empty:
        sub = " ".join(clause)
        expanded.extend(or_alternatives(sub) if "OR" in clause else [sub])
        if len(expanded) >= OR_EXPANSION_LIMIT:
            break
    return list(dict.fromkeys(expanded))[:OR_EXPANSION_LIMIT]


def or_alternatives(query: str) -> list[str]:
    """
    Expands ``OR`` into the separate queries it stands for.

    Follows web search precedence: ``OR`` joins the term or parenthesised group
    on each side of it, and every other term applies to all alternatives, so
    ``site:x.com "Ann Lee" OR "A. Lee"`` gives ``site:x.com "Ann Lee"`` and
    ``site:x.com "A. Lee"``. A query without ``OR`` comes back unchanged as the
    only item.
    """
    tokens = query_tokens(query)
    if "OR" not in tokens:
        return [query]
    site_split = _split_top_level_site_or(tokens)
    if site_split is not None:
        return site_split
    pos = 0

    def atom() -> list[list[str]]:
        nonlocal pos
        token = tokens[pos]
        pos += 1
        if token != "(":
            return [[token]]
        inner = sequence()
        if pos < len(tokens):      # the closing ")"
            pos += 1
        return inner

    def item() -> list[list[str]]:
        nonlocal pos
        options = atom()
        while (pos + 1 < len(tokens) and tokens[pos] == "OR"
               and tokens[pos + 1] not in (")", "OR")):
            pos += 1
            options = (options + atom())[:OR_EXPANSION_LIMIT]
        return options

    def sequence() -> list[list[str]]:
        nonlocal pos
        combos: list[list[str]] = [[]]
        while pos < len(tokens) and tokens[pos] != ")":
            if tokens[pos] == "OR":    # nothing on its left to join
                pos += 1
                continue
            options = item()
            combos = [c + o for c in combos for o in options][:OR_EXPANSION_LIMIT]
        return combos

    combos: list[list[str]] = [[]]
    while pos < len(tokens):
        part = sequence()
        combos = [c + p for c in combos for p in part][:OR_EXPANSION_LIMIT]
        pos += 1                       # an unmatched ")" ends a sequence early
    queries = [" ".join(terms) for terms in combos if terms]
    return list(dict.fromkeys(queries)) or [query]
