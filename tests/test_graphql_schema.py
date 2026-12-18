"""Offline validation of every GraphQL query against the vendored GitHub schema.

Checks:
1. Every queried field exists on its parent type/interface.
2. Every inline fragment (`... on Type`) targets a valid concrete or
   interface type for the parent type/union/interface.
3. Every argument name exists on the field in the schema and every
   `$variable` referenced is declared on the operation.
4. Every connection `first`/`last` argument is within GitHub's 1..100
   range, and the worst-case total node count is strictly below GitHub's
   500,000-node limit.
"""

from pathlib import Path
import re

import pytest

from github_backup.discussions import (
    _DISCUSSION_COMMENTS_QUERY,
    _DISCUSSION_REPLIES_QUERY,
    _LIST_DISCUSSIONS_QUERY,
)
from github_backup.github_backup import _build_repo_metadata_graphql_query
from github_backup.projects import (
    _LIST_ORG_PROJECTS_QUERY,
    _PROJECT_DETAILS_QUERY,
    _PROJECT_ITEMS_QUERY,
)

GITHUB_MAX_NODES = 500_000
SCHEMA_PATH = Path(__file__).parent / "github_schema.graphql"

_TOKEN_RE = re.compile(
    r"""
    (?P<comment>\#[^\n]*)
    | (?P<ws>[\s,]+)
    | (?P<spread>\.\.\.)
    | (?P<punct>[{}\(\)\[\]:!=\$@&|])
    | (?P<int>-?\d+)
    | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
    """,
    re.VERBOSE,
)


def _tokenize(text):
    tokens = []
    pos = 0
    while pos < len(text):
        match = _TOKEN_RE.match(text, pos)
        if not match:
            snippet = text[pos : pos + 20]
            raise ValueError(f"Unexpected token at {pos}: {snippet!r}")
        kind = match.lastgroup
        if kind not in ("comment", "ws"):
            tokens.append((kind, match.group()))
        pos = match.end()
    return tokens


class _Parser:
    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    def peek(self, offset=0):
        idx = self.pos + offset
        return self.tokens[idx] if idx < len(self.tokens) else (None, None)

    def consume(self, expected=None):
        kind, val = self.peek()
        if expected is not None and val != expected:
            raise ValueError(f"Expected {expected!r}, got {val!r} at {self.pos}")
        self.pos += 1
        return kind, val


def _parse_schema(sdl_text):
    parser = _Parser(_tokenize(sdl_text))
    types = {}  # name -> {"kind": ..., "fields": {name: (type, args)}, "impls": set}
    unions = {}  # name -> set(member_names)

    def parse_type_ref():
        if parser.peek()[1] == "[":
            parser.consume("[")
            inner = parse_type_ref()
            parser.consume("]")
            if parser.peek()[1] == "!":
                parser.consume("!")
            return inner
        _, name = parser.consume()
        if parser.peek()[1] == "!":
            parser.consume("!")
        return name

    while parser.peek()[0] is not None:
        _, kw = parser.consume()
        if kw == "scalar":
            _, name = parser.consume()
            types[name] = {"kind": "scalar", "fields": {}, "impls": set()}
        elif kw == "enum":
            _, name = parser.consume()
            parser.consume("{")
            while parser.peek()[1] != "}":
                parser.consume()
            parser.consume("}")
            types[name] = {"kind": "enum", "fields": {}, "impls": set()}
        elif kw == "input":
            _, name = parser.consume()
            parser.consume("{")
            fields = {}
            while parser.peek()[1] != "}":
                _, fname = parser.consume()
                parser.consume(":")
                ftype = parse_type_ref()
                fields[fname] = (ftype, set())
            parser.consume("}")
            types[name] = {"kind": "input", "fields": fields, "impls": set()}
        elif kw == "union":
            _, name = parser.consume()
            parser.consume("=")
            if parser.peek()[1] == "|":
                parser.consume("|")
            members = set()
            while True:
                _, member = parser.consume()
                members.add(member)
                if parser.peek()[1] == "|":
                    parser.consume("|")
                else:
                    break
            unions[name] = members
            types[name] = {"kind": "union", "fields": {}, "impls": set()}
        elif kw in ("type", "interface"):
            _, name = parser.consume()
            impls = set()
            if parser.peek()[1] == "implements":
                parser.consume("implements")
                if parser.peek()[1] == "&":
                    parser.consume("&")
                while True:
                    _, iface = parser.consume()
                    impls.add(iface)
                    if parser.peek()[1] == "&":
                        parser.consume("&")
                    else:
                        break
            parser.consume("{")
            fields = {}
            while parser.peek()[1] != "}":
                _, fname = parser.consume()
                args = set()
                if parser.peek()[1] == "(":
                    parser.consume("(")
                    while parser.peek()[1] != ")":
                        _, aname = parser.consume()
                        parser.consume(":")
                        parse_type_ref()
                        args.add(aname)
                    parser.consume(")")
                parser.consume(":")
                ftype = parse_type_ref()
                fields[fname] = (ftype, args)
            parser.consume("}")
            types[name] = {"kind": kw, "fields": fields, "impls": impls}
        else:
            raise ValueError(f"Unsupported SDL keyword: {kw!r}")
    return types, unions


def _parse_query(query_text):
    parser = _Parser(_tokenize(query_text))

    def parse_value():
        kind, val = parser.peek()
        if val == "$":
            parser.consume("$")
            _, vname = parser.consume()
            return ("var", vname)
        if val == "{":
            parser.consume("{")
            obj = {}
            while parser.peek()[1] != "}":
                _, k = parser.consume()
                parser.consume(":")
                obj[k] = parse_value()
            parser.consume("}")
            return ("obj", obj)
        if val == "[":
            parser.consume("[")
            items = []
            while parser.peek()[1] != "]":
                items.append(parse_value())
            parser.consume("]")
            return ("list", items)
        parser.consume()
        if kind == "int":
            return ("int", int(val))
        return ("lit", val)

    def parse_selection_set():
        parser.consume("{")
        items = []
        while parser.peek()[1] != "}":
            if parser.peek()[1] == "...":
                parser.consume("...")
                parser.consume("on")
                _, type_cond = parser.consume()
                sub = parse_selection_set()
                items.append(("fragment", type_cond, sub))
            else:
                _, fname = parser.consume()
                args = {}
                if parser.peek()[1] == "(":
                    parser.consume("(")
                    while parser.peek()[1] != ")":
                        _, aname = parser.consume()
                        parser.consume(":")
                        args[aname] = parse_value()
                    parser.consume(")")
                sub = parse_selection_set() if parser.peek()[1] == "{" else []
                items.append(("field", fname, args, sub))
        parser.consume("}")
        return items

    parser.consume("query")
    if parser.peek()[0] == "name":
        parser.consume()
    declared_vars = set()
    if parser.peek()[1] == "(":
        parser.consume("(")
        while parser.peek()[1] != ")":
            parser.consume("$")
            _, vname = parser.consume()
            declared_vars.add(vname)
            parser.consume(":")
            if parser.peek()[1] == "[":
                parser.consume("[")
                parser.consume()
                if parser.peek()[1] == "!":
                    parser.consume("!")
                parser.consume("]")
            else:
                parser.consume()
            if parser.peek()[1] == "!":
                parser.consume("!")
        parser.consume(")")
    selections = parse_selection_set()
    return declared_vars, selections


def _valid_fragment_targets(parent_type, types, unions):
    """Return every type name allowed in `... on <Type>` inside parent_type."""
    info = types[parent_type]
    if info["kind"] == "union":
        targets = set(unions[parent_type])
        # Interfaces implemented by any union member are also valid in GraphQL
        for member in list(targets):
            targets.update(types[member]["impls"])
        return targets
    if info["kind"] == "interface":
        targets = {parent_type}
        for name, tinfo in types.items():
            if parent_type in tinfo["impls"]:
                targets.add(name)
        return targets
    return {parent_type} | info["impls"]


def validate_query(query_text, types, unions, variables=None):
    """Validate query against schema and return worst-case GitHub node count."""
    variables = variables or {}
    declared_vars, selections = _parse_query(query_text)

    def check_vars(val):
        kind, payload = val
        if kind == "var":
            if payload not in declared_vars:
                raise AssertionError(f"Undeclared variable ${payload}")
        elif kind == "obj":
            for v in payload.values():
                check_vars(v)
        elif kind == "list":
            for v in payload:
                check_vars(v)

    def resolve_limit(args):
        for key in ("first", "last"):
            if key in args:
                kind, payload = args[key]
                if kind == "int":
                    val = payload
                elif kind == "var":
                    if payload not in variables:
                        raise AssertionError(
                            f"Missing variable value for ${payload} in node budget check"
                        )
                    val = variables[payload]
                else:
                    raise AssertionError(f"Non-integer {key} argument: {args[key]!r}")
                if not (1 <= val <= 100):
                    raise AssertionError(f"Connection {key}={val} outside 1..100")
                return val
        return None

    def walk(parent_type, items):
        total_nodes = 0
        for item in items:
            if item[0] == "fragment":
                _, target, sub = item
                if target not in types:
                    raise AssertionError(f"Unknown fragment type {target!r}")
                allowed = _valid_fragment_targets(parent_type, types, unions)
                if target not in allowed:
                    raise AssertionError(
                        f"Fragment `... on {target}` is not valid on {parent_type!r}"
                    )
                total_nodes += walk(target, sub)
                continue

            _, fname, args, sub = item
            if fname == "__typename":
                continue
            parent_fields = types[parent_type]["fields"]
            if fname not in parent_fields:
                raise AssertionError(
                    f"Field {fname!r} does not exist on GraphQL type {parent_type!r}"
                )
            child_type, allowed_args = parent_fields[fname]
            for aname, aval in args.items():
                if aname not in allowed_args:
                    raise AssertionError(
                        f"Argument {aname!r} is not valid on {parent_type}.{fname}"
                    )
                check_vars(aval)
            limit = resolve_limit(args)
            sub_nodes = walk(child_type, sub) if sub else 0
            if limit is not None:
                total_nodes += limit * (1 + sub_nodes)
            else:
                total_nodes += sub_nodes
        return total_nodes

    return walk("Query", selections)


@pytest.fixture(scope="module")
def github_schema():
    return _parse_schema(SCHEMA_PATH.read_text(encoding="utf-8"))


def test_all_production_graphql_queries_validate_and_stay_under_node_limit(
    github_schema,
):
    types, unions = github_schema
    repo_meta_query = _build_repo_metadata_graphql_query(
        {
            "issues": True,
            "pulls": True,
            "pull_details": True,
            "milestones": True,
            "labels": True,
            "releases": True,
            "projects": True,
        }
    )
    queries = [
        (
            "RepoMetadata",
            repo_meta_query,
            {
                "issuesFirst": 50,
                "pullsFirst": 50,
                "milestonesFirst": 100,
                "labelsFirst": 100,
                "releasesFirst": 50,
            },
        ),
        ("_LIST_ORG_PROJECTS_QUERY", _LIST_ORG_PROJECTS_QUERY, {}),
        ("_PROJECT_DETAILS_QUERY", _PROJECT_DETAILS_QUERY, {}),
        ("_PROJECT_ITEMS_QUERY", _PROJECT_ITEMS_QUERY, {}),
        ("_LIST_DISCUSSIONS_QUERY", _LIST_DISCUSSIONS_QUERY, {}),
        ("_DISCUSSION_COMMENTS_QUERY", _DISCUSSION_COMMENTS_QUERY, {}),
        ("_DISCUSSION_REPLIES_QUERY", _DISCUSSION_REPLIES_QUERY, {}),
    ]
    for name, query, variables in queries:
        nodes = validate_query(query, types, unions, variables=variables)
        assert nodes < GITHUB_MAX_NODES, (
            f"{name} worst-case node count {nodes} >= {GITHUB_MAX_NODES}"
        )


def test_schema_validator_catches_invalid_field_and_over_budget_query(github_schema):
    types, unions = github_schema

    bad_field_query = """
    query BadField($owner: String!, $name: String!) {
      repository(owner: $owner, name: $name) {
        nonExistentField
      }
    }
    """
    with pytest.raises(AssertionError, match="does not exist"):
        validate_query(bad_field_query, types, unions)

    bad_fragment_query = """
    query BadFragment($login: String!, $number: Int!) {
      organization(login: $login) {
        projectV2(number: $number) {
          items(first: 10) {
            nodes {
              content {
                ... on Discussion { id }
              }
            }
          }
        }
      }
    }
    """
    with pytest.raises(AssertionError, match="not valid on"):
        validate_query(bad_fragment_query, types, unions)

    # The old pre-rework bug: 100 items * 50 fieldValues * 110 inner nodes > 500k
    over_budget_query = """
    query OverBudget($login: String!, $number: Int!) {
      organization(login: $login) {
        projectV2(number: $number) {
          items(first: 100) {
            nodes {
              fieldValues(first: 50) {
                nodes {
                  ... on ProjectV2ItemFieldUserValue { users(first: 50) { nodes { login } } }
                  ... on ProjectV2ItemFieldLabelValue { labels(first: 50) { nodes { name } } }
                  ... on ProjectV2ItemFieldReviewerValue { reviewers(first: 50) { nodes { __typename } } }
                }
              }
            }
          }
        }
      }
    }
    """
    nodes = validate_query(over_budget_query, types, unions)
    assert nodes > GITHUB_MAX_NODES
