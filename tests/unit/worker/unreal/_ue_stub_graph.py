# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Movie Render Graph of the stub ``unreal`` module (``_ue_stub``, which re-exports all of this): its wiring, the
two nodes that switch between paths, and the walk behind ``get_nodes_for_branch`` (#743).

A graph is ``{output name: chain}``, in the order of the Outputs node's pins. A chain is a list of nodes from the
Outputs node towards the Inputs node, which it reaches unless it ends with ``UNCONNECTED``. A Branch or Select node
ends its chain: its ``inputs`` are ``(pin label, chain)`` for every connected pin, in pin order. An empty chain is a
pin wired straight to the Inputs node. A node may stand in several chains, with the same nodes after it.
"""
import types

from tests.unit.worker.unreal._ue_stub_mrq import MovieGraphNode

UNCONNECTED = 'nothing connected'
_OUTPUTS, _INPUTS = 'Outputs node', 'Inputs node'


class _Switch(MovieGraphNode):
    def __init__(self, inputs=(), **props):
        super().__init__(**props)
        self.inputs = list(inputs)


class MovieGraphBranchNode(_Switch):
    """Pins in UE's order: ``True``, ``False`` (``MovieGraphBranchNode.cpp``)."""


class MovieGraphSelectNode(_Switch):
    """Pins in UE's order: the options as listed, then ``Default`` (``MovieGraphSelectNode.cpp``)."""


def _wire(edges, node, label, chain):
    """Connect ``node``'s input pin ``label`` to the first node of ``chain``, and so on up to the Inputs node."""
    if not chain:
        edges[id(node)].append((label, _INPUTS))
        return
    first, rest = chain[0], chain[1:]
    if first is UNCONNECTED:
        return
    edges[id(node)].append((label, first))
    if id(first) in edges:  # shared by several chains: wired once
        return
    edges[id(first)] = []
    if isinstance(first, _Switch):
        assert not rest, "a Branch or Select node ends its chain; what follows is in its inputs"
        for pin, option in first.inputs:
            _wire(edges, first, pin, option)
    else:
        _wire(edges, first, '', rest)


class MovieGraphConfig:
    def __init__(self, branches, subgraphs=()):
        self.branches, self.subgraphs = branches, list(subgraphs)

    def get_branch_names(self):
        return list(self.branches)

    def get_nodes_for_branch(self, cls, branch, exact_match):
        """``UMovieGraphConfig::GetNodesForBranch`` and ``VisitUpstreamNodes_Recursive`` (UE 5.8.4,
        ``MovieGraphConfig.cpp:1542-1604, 2192-2232``): depth first over the input pins in pin order, with one
        "inside the branch" flag for the whole walk. A node wired into a pin labelled like the branch sets it, the
        Inputs node clears it; while it is clear a node is neither listed nor followed. So the nodes that only a
        later pin of a Branch or Select node reaches are missed once the first path came to the Inputs node."""
        edges = {id(_OUTPUTS): []}
        for name, chain in self.branches.items():
            _wire(edges, _OUTPUTS, name, chain)
        feeds = {}
        for pins in edges.values():
            for label, node in pins:
                feeds.setdefault(id(node), set()).add(label)
        found, visited, inside = [], set(), False

        def callback(node):
            nonlocal inside
            inside = (inside or branch in feeds[id(node)]) and node is not _INPUTS
            if inside and node not in found and (type(node) is cls if exact_match else isinstance(node, cls)):
                found.append(node)
            return inside

        def visit(node):
            if id(node) in visited:
                return
            visited.add(id(node))
            for _label, upstream in edges[id(node)]:
                if callback(upstream):
                    visit(upstream)
        visit(_OUTPUTS)
        return found

    def get_output_node(self):
        return _OUTPUTS

    def insert_before(self, target, cls, pin):
        """``UMovieGraphConfig::InsertBefore`` (``MovieGraphConfig.cpp:885``): a new node between ``target``'s input pin
        and what was connected there. Only the Outputs node is a target here."""
        assert target is _OUTPUTS and pin in self.branches
        node = cls()
        self.branches[pin] = [node, *self.branches[pin]]
        return node

    def get_all_contained_subgraphs(self):
        return self.subgraphs

    def get_class(self):
        return types.SimpleNamespace(get_name=lambda: 'MovieGraphConfig')


GRAPH_CLASSES = (MovieGraphConfig, MovieGraphBranchNode, MovieGraphSelectNode)
