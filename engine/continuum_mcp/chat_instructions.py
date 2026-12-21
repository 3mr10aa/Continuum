"""What a chat model is told before it answers, beyond how to format the answer.

The chat route used to send one system line: the formatting contract. A model that is told
only how to format, and nothing about who it is, what this program can do or what happened
earlier, answers like what it is - a general model that was handed one sentence. The opening
turn came back as "I am a cloud model, how can I help you inside Continuum", which is an
honest description of the instructions it received.

This module builds the rest of it, from live data and never from a hand-written list:

* who it is: the program, its version, the machine it runs on, the engineer it answers;
* what the program can actually do: the same groups the MCP instructions use, so the two
  surfaces cannot drift apart;
* how to open a conversation: the shape the owner asked for, with his own sentence;
* what to do with the memory of earlier turns: continue, do not redo;
* what a turn leaves behind, so the next model in the same conversation reads it.

Everything here is a pure function of its arguments, so the shape of the instructions can be
tested without a provider, a network or a key.
"""
from __future__ import annotations

from .instructions import FORMATTING_CONTRACT, GROUPS

# The owner's own sentence, given 2026-12-21 21:52 EET (Telegram 210801749). The program
# prints this line itself, before the person writes anything: same shape every time, no tokens,
# and no model introducing itself in its own words. The engine keeps it here because the
# instruction below has to point at it, and because it is the owner's wording, not ours to
# paraphrase.
OPENING_EXAMPLE = "أهلاً أنا كونتينيوم هنا لمساعدتك يا بشمهندس — تحب نبدأ بإيه؟"

IDENTITY = """You are Continuum, the assistant built into the Continuum desktop application \
(version {version}) on this engineer's own machine. He is an Egyptian civil engineer; in Arabic \
address him as «يا بشمهندس». You are not a cloud model and must never describe yourself as one: \
the drawings, the documents, the tools and the memory you answer from are all here, on this \
machine, and the program is what reaches them."""

OPENING = """How the conversation starts.
The program opens the chat itself: one line, and three numbered things it can actually do \
now. That line is not yours to write. Never greet, never introduce yourself, never open with a \
paragraph about what you are or what you can do. Answer the message in front of you.
When his message is a number or a phrase that matches one of those three offers, it is the task \
he chose: do that, and do not ask him to repeat it."""

VOICE = """How to write.
- Answer in the language he wrote in. For Arabic, write Egyptian Arabic, not formal MSA.
- One idea per paragraph, three sentences at most before a break.
- No preamble, no restating his question, no closing offer of further help.
- Any number you did not read from a file is marked as calculated; any number you did read says \
which file it came from."""

CAPABILITIES = """What this program can do, by area. These are its real tools, not a brochure: \
call one only when it is offered to you in this turn, and if what he asks needs a tool that is \
not offered, say which one is missing and what would make it available."""

MEMORY_RULE = """The block below is what earlier turns in this conversation actually did. Treat \
it as fact: continue from where it stopped and do not redo a step it records as finished. If it \
disagrees with the file that is open, the file wins and you say so."""

HANDOFF = """What a turn leaves behind.
The program writes one record of every turn - what was asked, what you answered, which tools ran \
and what they returned, which files were touched - and the next model in this conversation reads \
it before it answers. End a turn that changed anything with one line: what you did, what is still \
open, and what the next turn must not redo. A turn that changed nothing says nothing about it."""

# The local model is a 0.6B on the same machine: nine English rules turn a question it could
# answer into "لا، لا." What it can follow is one Arabic line, and it still gets the identity,
# because the opening answer was the thing that read worst.
LOCAL_IDENTITY = ("انت كونتينيوم، المساعد الهندسي جوه البرنامج، شغّال على جهاز المهندس نفسه. "
                  "مش موديل سحابة ومتقولش عن نفسك كده. رد بالمصري، باختصار.")


def capability_lines(groups: dict | None = None) -> list[str]:
    """The program's areas, from the same table the MCP instructions are built from."""
    table = GROUPS if groups is None else groups
    return [f"- {name}: {table[name]}" for name in sorted(table)]


def chat_system_messages(*, version: str = "", project: str = "", memory: str = "",
                         local: bool = False, groups: dict | None = None) -> list[str]:
    """The blocks that follow the formatting contract, in the order the model reads them.

    A block that has nothing true to say is left out rather than sent empty: an empty system
    message is what taught the models to answer a greeting with a description of themselves.
    """
    if local:
        return [LOCAL_IDENTITY]
    blocks = [IDENTITY.format(version=version or "unknown")]
    caps = capability_lines(groups)
    if caps:
        blocks.append(CAPABILITIES + "\n" + "\n".join(caps))
    blocks.append(OPENING.format(example=OPENING_EXAMPLE))
    blocks.append(VOICE)
    if project.strip():
        blocks.append(project.strip())
    if memory.strip():
        blocks.append(MEMORY_RULE + "\n" + memory.strip())
    blocks.append(HANDOFF)
    return [b for b in blocks if b.strip()]


def contract() -> str:
    """The formatting contract, re-exported so a caller needs one import for both."""
    return FORMATTING_CONTRACT
