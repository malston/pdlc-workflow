# User guide

This guide covers day-to-day use. You don't need to write code. You do need to type messages in a terminal window and answer questions.

pdlc must be set up first. That happens once per project, and it takes some comfort with the command line. If that isn't you, ask someone to follow [Setup](setup.md) for you.

## Who does what

| Who | Job |
|---|---|
| **You** | Decide what to build, answer questions, and say yes or no to each change |
| **Coordinator** | Runs the work, starts the builder, and brings you the questions |
| **Advisor** | Writes the instructions for each task, and reviews the result |
| **Builder** | Does one task, tests it, and hands it over |

## Words you will see

- **Session:** a chat window with one helper. They run side by side in an app called Rex.
- **Task:** one small piece of work, with its own number or name.
- **Push:** send finished work to GitHub, where it can be reviewed. Your project doesn't change yet.
- **Pull request (PR):** a proposed change on GitHub, waiting for a yes.
- **Checks:** tests that GitHub runs on a proposed change by itself. Whoever sets up your project on GitHub adds these.
- **Merge:** add the change to your project.

## Before your first task

The helpers work from three things you give them:

- **A description** of what you're building.
- **A list of tasks.** For each one, say how you'll know it's done.
- **A plan.** The order the tasks go in, and which ones depend on others.

They are plain text files in your project. You can ask Claude to help you write them.

## Start the day

1. Open Rex and go to the coordinator's session.
2. Type `Run your restart procedure.`
3. Read its short answer. It tells you where the work stands and what comes next, and then it waits for you.
4. Do the same in the advisor's session.

The first time, Claude Code may ask whether you trust the project folder. Answer that before you go on.

## Get a task done

1. **Ask the advisor for the instructions.** Type `Write the prompt for the next task.`
2. **Tell the coordinator to begin.** For example, `Start task 12.` It starts a builder and gives it the instructions.
3. **Leave it to work.** Check the coordinator's session now and then for questions.
4. **Answer questions.** They come one at a time, with a recommendation first. If one isn't clear, type `Explain that in plain English.`
5. **Say yes or no to the push.** The builder has finished and wants its work reviewed.
6. **Say yes or no to the merge.** The advisor has said the change is ready, and the checks have passed. Your yes adds it to your project.

Before you say yes to a merge, you can ask the coordinator:

- `What does this change, in plain English?`
- `What did the advisor find?`
- `What could go wrong?`

## If something looks wrong

- **You don't know what's going on.** Ask the coordinator, `What is running, and what do you need from me?`
- **You change your mind.** Tell the coordinator to stop. Work that hasn't been merged isn't part of your project.
- **The coordinator says it's due for a restart.** This is normal in long sessions. It saves its notes first. Close its session by running `rex kill <prefix>-coordinator` in a terminal. `<prefix>` is your project's short name, the first part of the session's name in Rex. Closing the window or quitting Claude is not enough. Then start it again with the command in [Setup, step 6](setup.md#6-start-each-role), and type `Run your restart procedure.`
- **You see FAIL, NOT BLOCKED or ERROR** when a session starts. A safety check didn't pass. Don't go on until it's fixed. [Setup, step 5](setup.md#5-check) explains the check.
- **Every command is refused.** The message says what is wrong, and usually how to fix it. Make the fix in a plain terminal, since the helpers can't.

## Good to know

- **AI makes mistakes, and so can the AI that reviews it.** Your yes is the last check, so ask until you're sure.
- **The folder protection is a safety net.** It blocks commands that name a private folder. It can't stop every program that might open one.
- **Several helpers use more of your Claude plan** than one chat does.
