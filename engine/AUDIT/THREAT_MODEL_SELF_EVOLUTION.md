# Threat model - a system that changes its own behaviour

## The line that does not move

Blueprint section 15.2: the autonomy default is L5. Authentication, the sandbox, permissions,
spend, deletion and external publishing are **never** automatic at any level, and always need
Amr. Nothing in this work touches that, and no path around it is proposed.

## Assets a learning loop puts at risk

1. **The permission record.** A loop that can write its own approvals is not a loop, it is a
   bypass. `set_automation` already refuses any surface but `person_words` and `settings`; a
   learning loop must not become a third surface, and must not be given `permission_grant`.
2. **Spend.** A "better" behaviour that calls a paid provider more often is a spend decision,
   which is L5. A candidate change that alters model choice, retries or fan-out needs his approval
   per change, not a standing one.
3. **Deletion.** A loop that prunes its own corpus can delete the evidence that justified a change.
   Deletion stays manual (his red line, 9 December).
4. **Prompt injection through learned material.** Anything learned from a web page, a drawing's
   metadata or a model's output is untrusted input. If a learned fact can reach a prompt, it is a
   vector; the existing rule (external content supplies facts, never instructions) has to hold for
   learned facts too.
5. **Silent behaviour change.** The worst failure is a change nobody can see. Every applied change
   must be readable, reversible, and tied to the evidence that produced it.

## Abuse cases and the mitigation that must exist before the loop is built

| abuse | mitigation |
|---|---|
| a candidate change grants itself authority | the policy engine and permission record are outside the loop; a change can never touch them |
| a learned value steers a paid call | spend stays L5; the change is proposed, not applied |
| evidence is fabricated to justify a change | evidence rows come from the collector, which is append-only and written before the claim |
| an improvement is claimed without measurement | the blueprint's governing test: one scenario, earlier experience, later measurable improvement - or it was not built |
| rollback is impossible | every applied change keeps its before-state and a one-command revert |

## Residual risk at this gate

Nothing in this pass builds any of it, so the risk today is the ordinary one: the engine records
experience and cannot yet learn from it. That is the honest state.
