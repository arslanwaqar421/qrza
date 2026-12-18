"""Who owes whom for one expense, net first.

Each person's net is what they paid minus their share. People with a negative
net are debtors, people with a positive net are creditors, and nobody else gets
a debt. Each debtor's total (minus their net) is split across the creditors in
proportion to each creditor's net, rounded per debtor by largest remainder.

Rounding each debtor on its own can leave a creditor a minor unit or more above
or below their net. Reconciliation then moves single minor units inside debtor
rows, from a cell that was rounded up to one that was rounded down, so that each
cell only ever flips between its floor and its ceiling. Choosing those moves is
a maximum flow from over-paid to under-paid creditor columns through debtor rows,
solved with Dinic's algorithm in O(E * sqrt(V)) for E cells. A full fix always
exists, because a proportional matrix with whole row and column totals has a
rounding that keeps both. So every debt stays within one minor unit of its exact
proportion, every debtor pays exactly their net, and every creditor receives
exactly their net. Zero amounts are dropped.

At most ``MAX_EXPENSE_PEOPLE`` people (payers and sharers together) may be on
one expense, which bounds the work.

Order is deterministic and independent of how the caller built its mappings:
people are ordered by UUID value, and that order breaks every tie.
"""

import uuid
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass

from qrza.core.money import MAX_EXPENSE_PEOPLE, CurrencyMismatchError, Money


class AllocationError(ValueError):
    """The payments and shares do not describe a valid expense."""


@dataclass(frozen=True, slots=True)
class Debt:
    debtor: uuid.UUID
    creditor: uuid.UUID
    amount: Money


def allocate_debts(
    payments: Mapping[uuid.UUID, Money], shares: Mapping[uuid.UUID, Money]
) -> list[Debt]:
    """Debts for one expense, ordered by debtor then creditor UUID."""
    if not payments:
        raise AllocationError("an expense needs at least one payer")
    if not shares:
        raise AllocationError("an expense needs at least one share")
    people_set = payments.keys() | shares.keys()
    if len(people_set) > MAX_EXPENSE_PEOPLE:
        raise AllocationError(f"an expense has at most {MAX_EXPENSE_PEOPLE} people")
    currency = next(iter(payments.values())).currency
    if any(m.currency != currency for m in (*payments.values(), *shares.values())):
        raise CurrencyMismatchError("payments and shares must be in one currency")
    if any(m.is_zero() for m in payments.values()):
        raise AllocationError("every payer must pay more than zero")
    paid = sum(m.minor_units for m in payments.values())
    if paid != sum(m.minor_units for m in shares.values()):
        raise AllocationError("payments and shares must add up to the same amount")

    people = sorted(people_set, key=lambda u: u.int)
    net = {u: _units(payments.get(u)) - _units(shares.get(u)) for u in people}
    debtors = [u for u in people if net[u] < 0]
    creditors = [u for u in people if net[u] > 0]
    owed = [-net[d] for d in debtors]
    due = [net[c] for c in creditors]

    rows = _round_rows(owed, due)
    _reconcile(rows, owed, due)
    return [
        Debt(d, c, Money(rows[i][j].units, currency))
        for i, d in enumerate(debtors)
        for j, c in enumerate(creditors)
        if rows[i][j].units > 0
    ]


@dataclass(slots=True)
class _Cell:
    units: int
    floor: int
    remainder: int  # numerator of the exact share's fractional part

    def can_give(self) -> bool:
        return self.units > self.floor

    def can_take(self) -> bool:
        return self.units == self.floor and self.remainder > 0


def _units(money: Money | None) -> int:
    return 0 if money is None else money.minor_units


def _round_rows(owed: list[int], due: list[int]) -> list[list[_Cell]]:
    """Largest remainder per debtor; ties go to the earlier creditor."""
    weight = sum(due)
    rows: list[list[_Cell]] = []
    for amount in owed:
        row = [_Cell(amount * c // weight, amount * c // weight, amount * c % weight) for c in due]
        leftover = amount - sum(cell.units for cell in row)
        order = sorted(range(len(row)), key=lambda j: (-row[j].remainder, j))
        for j in order[:leftover]:
            row[j].units += 1
        rows.append(row)
    return rows


def _reconcile(rows: list[list[_Cell]], owed: list[int], due: list[int]) -> None:
    """Flip rounded cells inside rows until every creditor column equals its net.

    Nodes: a source, each creditor column, each debtor row, a sink. The source
    feeds each over-paid column its excess; column j -> row i when cell (i, j) was
    rounded up; row i -> column k when cell (i, k) was rounded down and is not
    exact; each under-paid column drains its deficit to the sink. Every inner edge
    has capacity 1, so a cell moves at most one unit, and a row passes on exactly
    what it takes in, so its total is kept.
    """
    columns = len(due)
    excess = [sum(row[j].units for row in rows) - due[j] for j in range(columns)]
    needed = sum(e for e in excess if e > 0)
    if needed == 0:
        return
    graph = _FlowGraph(2 + columns + len(rows))
    source, sink = 0, 1
    for j, e in enumerate(excess):
        if e > 0:
            graph.add_edge(source, 2 + j, e)
        elif e < 0:
            graph.add_edge(2 + j, sink, -e)
    moves: list[tuple[int, int, int, int]] = []  # (edge, row, column, change)
    for i, row in enumerate(rows):
        node = 2 + columns + i
        for j, cell in enumerate(row):
            if cell.can_give():
                moves.append((graph.add_edge(2 + j, node, 1), i, j, -1))
            elif cell.can_take():
                moves.append((graph.add_edge(node, 2 + j, 1), i, j, 1))
    if graph.max_flow(source, sink) != needed:  # impossible for a proportional matrix
        raise AllocationError("could not balance the debts")
    for edge, i, j, change in moves:
        if graph.capacity[edge] == 0:  # the unit went through this cell
            rows[i][j].units += change
    if any(sum(c.units for c in row) != o for row, o in zip(rows, owed, strict=True)) or any(
        sum(row[j].units for row in rows) != d for j, d in enumerate(due)
    ):
        raise AllocationError("could not balance the debts")


class _FlowGraph:
    """Integer-capacity directed graph with Dinic's maximum flow; deterministic."""

    def __init__(self, nodes: int) -> None:
        self.adjacent: list[list[int]] = [[] for _ in range(nodes)]
        self.target: list[int] = []
        self.capacity: list[int] = []

    def add_edge(self, start: int, end: int, capacity: int) -> int:
        """Add ``start -> end`` and its reverse; return the forward edge's index."""
        edge = len(self.target)
        self.target += [end, start]
        self.capacity += [capacity, 0]
        self.adjacent[start].append(edge)
        self.adjacent[end].append(edge + 1)
        return edge

    def max_flow(self, source: int, sink: int) -> int:
        flow = 0
        while (level := self._levels(source, sink)) is not None:
            cursor = [0] * len(self.adjacent)
            while pushed := self._push(source, sink, level, cursor):
                flow += pushed
        return flow

    def _levels(self, source: int, sink: int) -> list[int] | None:
        level = [-1] * len(self.adjacent)
        level[source] = 0
        queue = deque([source])
        while queue:
            node = queue.popleft()
            for edge in self.adjacent[node]:
                nxt = self.target[edge]
                if self.capacity[edge] > 0 and level[nxt] < 0:
                    level[nxt] = level[node] + 1
                    queue.append(nxt)
        return level if level[sink] >= 0 else None

    def _push(self, source: int, sink: int, level: list[int], cursor: list[int]) -> int:
        """Send one augmenting path's worth along the level graph; 0 when blocked."""
        path: list[int] = []  # edges from the source to the current node
        node = source
        while True:
            if node == sink:
                amount = min(self.capacity[e] for e in path)
                for e in path:
                    self.capacity[e] -= amount
                    self.capacity[e ^ 1] += amount
                return amount
            edges = self.adjacent[node]
            while cursor[node] < len(edges):
                edge = edges[cursor[node]]
                nxt = self.target[edge]
                if self.capacity[edge] > 0 and level[nxt] == level[node] + 1:
                    break
                cursor[node] += 1
            else:
                if node == source:
                    return 0
                level[node] = -1  # dead end for this phase
                edge = path.pop()
                node = self.target[edge ^ 1]
                cursor[node] += 1
                continue
            path.append(edges[cursor[node]])
            node = self.target[edges[cursor[node]]]
