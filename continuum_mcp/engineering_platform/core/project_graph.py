"""Small, deterministic project graph with referential-integrity checks."""
from dataclasses import dataclass, field
from typing import Any
from .contracts import canonical_digest
from .contracts import EngineeringElement, Finding

@dataclass
class ProjectGraph:
    elements: dict[str,EngineeringElement] = field(default_factory=dict)
    relations: list[tuple[str,str,str]] = field(default_factory=list)  # source, relation, target
    def add_element(self, element: EngineeringElement):
        if element.id in self.elements: raise ValueError(f'duplicate element id: {element.id}')
        self.elements[element.id]=element
    def relate(self, source: str, relation: str, target: str):
        if source not in self.elements or target not in self.elements: raise KeyError('relations must reference existing elements')
        if not relation.strip(): raise ValueError('relation type cannot be empty')
        item=(source,relation,target)
        if item in self.relations: raise ValueError('duplicate relation')
        self.relations.append(item)
    def validate(self):
        findings=[]
        containment={'contained_in','part_of','hosted_by'}
        parent_count={}
        adjacency={}
        for source,relation,target in self.relations:
            if source not in self.elements or target not in self.elements:
                findings.append(Finding('DANGLING_RELATION','error',f'{relation} relation has a missing endpoint.',(source,target)))
                continue
            if relation in containment:
                parent_count[source]=parent_count.get(source,0)+1
                adjacency.setdefault(source,[]).append(target)
        for element_id,count in parent_count.items():
            if count>1:
                findings.append(Finding('MULTIPLE_CONTAINMENT_PARENTS','error','Element has more than one containment/hosting parent.',(element_id,)))
        # Iterative three-colour DFS avoids Python recursion limits on large BIM graphs.
        colour = {}  # 0/unseen, 1/active, 2/complete
        cycle_node = None
        for start in sorted(adjacency):
            if colour.get(start, 0) != 0:
                continue
            colour[start] = 1
            stack = [(start, iter(sorted(adjacency.get(start, ()))))]
            while stack and cycle_node is None:
                node, children = stack[-1]
                try:
                    nxt = next(children)
                except StopIteration:
                    colour[node] = 2
                    stack.pop()
                    continue
                state = colour.get(nxt, 0)
                if state == 1:
                    cycle_node = nxt
                    break
                if state == 0:
                    colour[nxt] = 1
                    stack.append((nxt, iter(sorted(adjacency.get(nxt, ())))))
            if cycle_node is not None:
                break
        if cycle_node is not None:
            findings.append(Finding('RELATION_CYCLE','error','Containment/hosting graph contains a cycle.',(cycle_node,)))
        return findings

    def children_of(self, element_id: str, relation: str='contained_in'):
        return [self.elements[a] for a,r,b in self.relations if r==relation and b==element_id]

    def parent_of(self, element_id: str, relation: str='contained_in'):
        matches=[self.elements[b] for a,r,b in self.relations if r==relation and a==element_id]
        if len(matches)>1: raise ValueError('element has multiple parents for requested relation')
        return matches[0] if matches else None

    def snapshot_digest(self):
        return canonical_digest({'elements':[self.elements[k] for k in sorted(self.elements)],'relations':sorted(self.relations)})
    def by_kind(self, kind: str): return [e for e in self.elements.values() if e.kind==kind]
    def neighbors(self, element_id: str, relation: str|None=None):
        out=[]
        for a,r,b in self.relations:
            if a==element_id and (relation is None or r==relation): out.append(self.elements[b])
            elif b==element_id and (relation is None or r==relation): out.append(self.elements[a])
        return out
