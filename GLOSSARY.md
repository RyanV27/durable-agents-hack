# Glossary

Fleet Disruption Response: when a vehicle can no longer finish its deliveries, its remaining orders are re-planned onto other vehicles, approved by a person, and committed.

## Fleet

**Vehicle**
A truck in the fleet. There are six, T1–T6.

**Order**
A delivery to one location, carried by exactly one vehicle at a time.

**Assignment**
Which vehicle is currently responsible for an order. It is the present state of the world, not a record of how it got there.

**Delivered**
An order that has been dropped off. A delivered order has no assignment any more, but its history is kept.

## Disruption

**Incident**
An event that stops a vehicle from finishing its work. In the demo, the only incident is T6 breaking down. An incident *affects* vehicles, never orders directly.
_Avoid_: disruption (that names the whole response, not the event)

**Stranded Order**
An order that was assigned to an affected vehicle and not yet delivered when the incident happened. The set of stranded orders is what the response re-plans; its size is *N*.
_Avoid_: orphaned order, affected order

## Response

**Run**
One complete response to one incident, from detection until every stranded order is either committed or held. A run keeps the same identity across crashes and restarts. One incident has exactly one run.
_Avoid_: workflow, job

**Attempt**
One execution of one step within a run. A step interrupted by a crash gets a second attempt.

**Proposal**
A suggested new vehicle and route for one stranded order, with a short reason. A proposal changes nothing in the world until it is approved and committed.

**Revision**
A new proposal for the same stranded order, made because the world changed after the previous one (for example, its vehicle filled up). A revision needs its own approval. It is not an attempt: attempts come only from crashes.

**Decision**
A proposal that was approved and committed. It is the permanent record of what was chosen and why. Each stranded order has at most one decision per response.

**Re-assignment**
The change of an order's assignment that a decision causes.

**Transfer**
A rescue vehicle collecting a stranded order's goods from the broken vehicle, where it stopped, before delivering them.

**Approval**
A person's yes or no on one proposal. Each stranded order is approved or rejected on its own.

**Held**
A stranded order the run did not re-assign, because its proposal was rejected or no vehicle could take it. A held order waits for a person to deal with it outside the run.
