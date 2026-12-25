"""The one place a composite handle is built.

A handle is the name of an element: what a person reads on the screen and what a program
matches on. An element inside a block is named by its block, a line of a hatch by its hatch,
an attribute by its insert - and every one of those names is built here, so the same shape
cannot end up with one name in one path and another name in another.

Two readers expand the same blocks: the page's read (`unified/dxf_reader.py`) and the
analyzer's (`autodesk/tools/dxf.py`). They used to name children differently - one of them
not at all - so "the analyzer's block entities" and "the primitives inside blocks" were two
numbers with one name and could not be compared. Both call this.
"""


def child_handle(parent, own, index=None):
    """The name of a child: the parent's name, a slash, the child's own handle, and - when
    one record stands for several placed copies - that copy's index.

    A parent with no name leaves the child's name alone; a child with no handle of its own
    is named by its parent, which is still one name for one element.
    """
    own = "" if own in (None, "") else str(own)
    if index is not None:
        own = f"{own}[{index}]"
    if not parent:
        return own
    return f"{parent}/{own}" if own else str(parent)
