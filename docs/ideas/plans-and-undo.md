# Use every plan, undo every file

## Problem

How might we let people with more than one AI plan stop thinking about limits, and let an agent work on files without the fear of
finding a mistake later?

## Direction

**Plans.** Doji can read how full each plan is, so a job goes to the one with the most room. The user's choice of agent comes
first: another plan has to have clearly more left (15 points). An agent keeps a conversation until its plan is used up.

**Files.** Doji copies files before a job and compares after it. It doesn't matter which agent did the work, or how. Copies that
share their data make this fast: about 13,000 files in a second on btrfs.

## To check

- [ ] The look before a job doesn't slow anything down: it runs while the agent starts. Compare short jobs before and after.
- [ ] A week of normal work: does Undo ever take back something the user did themselves during a job?
- [ ] Does the small model pass on the right jobs, or too many?
- [ ] Does a job still go well when another agent takes over halfway?

## Not doing

- **Undo for websites and messages.** What was sent can't be taken back, so Doji asks before.
- **Snapshots of the whole disk.** They need administrator rights, and going back would undo the user's own work too.
- **Merging** a file that the user changed after the job. It stays as it is.
