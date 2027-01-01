# User guide

This guide covers day-to-day use. You don't need to write code. You do need to type messages in a terminal window and answer questions.

pdlc must be installed first. That happens once per computer, and it takes some comfort with the command line. If that isn't you, ask someone to follow steps 1 and 2 of [Setup](setup.md) for you.

## Who does what

| Who | Job |
|---|---|
| **You** | Decide what to build, answer questions, and say yes or no to each change |
| **Coordinator** | Sets up the project, runs the work, starts the advisor and the builder, and brings you the questions |
| **Advisor** | Writes the instructions for each task, and reviews the result |
| **Builder** | Does one task, tests it, and hands it over |
| **Expert** (optional) | Tells you what people usually do in a subject you don't know well. See [Ask an expert](#ask-an-expert) |
| **Inbox** (optional) | Shows what every project needs from you, in one list. See [See what every project needs](#see-what-every-project-needs) |

**Tell the coordinator about anything that changes the work:** a task, the order, a decision on a task, or a file for the project. Go to the advisor directly when you only want something explained, such as why it recommends an answer. Its session in Rex is named after your project, such as `coderay-advisor`. If it isn't open, ask the coordinator. If you do agree something with the advisor or the expert that changes the work, tell the coordinator. It doesn't know otherwise.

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

Each project has its own coordinator, named after the project. For a project called `coderay`, it's `coderay-coordinator`.

In any terminal, run this with your own project's name:

```sh
wf-start coderay
```

It opens the coordinator in Rex, takes you there, and types the first message for you. The coordinator loads your project's rules, runs the safety check, reads its notes, and tells you where things stand. Then it waits for you.

If you opened the coordinator that way and it's still open from yesterday, the same command takes you to it. Type `Run your restart procedure.` to have it check where things stand.

If the new session asks you something first, such as whether to load a file, answer it there. `wf-start` goes on by itself after your answer. If that takes you more than 2 minutes, it types nothing and shows you the command to run there.

It can't spot every kind of question. If you see its command typed in as the answer, get the shell back to its prompt, then run `wf-start coderay --here` there.

Inside Rex, you can add one of these to open it somewhere else:

| Add | Where it opens |
|---|---|
| `--window` | A new tab in this Rex session |
| `--split right` | Beside this one. `left`, `above` and `below` work too |
| `--here` | In the terminal you're in. This also names the Rex session after your project |

`wf-start` can't find a coordinator you opened with `--window` or `--split`. Go back to that tab or pane yourself. If you run `wf-start` again, you get a second coordinator on the same project.

**First time in this project?** Go to its folder and say which kit to use: `wf-start --kit addy`. A kit is a named set of Claude Code settings. Use one that pdlc is installed in; `claude-kit kits` lists yours. Claude Code may ask whether you trust the folder. Answer that first. Then the coordinator offers to set the project up. It asks first whether any folder should stay closed to the helpers. If so, it tells you what to add, and waits until you've done it. Then it reads your project, writes the settings, and asks you about anything it can't work out.

You don't start the advisor or the builders. The coordinator does that when it needs them. The two optional helpers are yours to start: [the expert](#ask-an-expert) and [the inbox](#see-what-every-project-needs). The advisor can also ask the expert a question by itself, and tells you when it did.

## Restart the coordinator

First type `/exit` to quit Claude. Then, in the same window, run one of these with your own project's name:

| When | Run | What you get |
|---|---|---|
| pdlc was updated | `wf-start coderay --resume --here` | The same conversation, with the coordinator's new instructions |
| The coordinator says it's due for a restart | `wf-start coderay --here` | A new conversation. The coordinator picks up from its notes |

Don't add `--resume` when it's due for a restart. A resumed conversation is as full as it was before, so nothing would get better.

With `--resume`, `wf-start` first says which conversation it takes. If it finds none, it starts nothing and shows you what to run instead. If the conversation is still open in another tab or window, it says so. Quit it there with `/exit`, then try again. If `wf-start` says it runs in the background, `/exit` isn't enough. Stop it with the command it prints. The conversation is kept.

If you started the coordinator with `--kit`, add the same one again, such as `wf-start coderay --resume --here --kit addy`. Otherwise `wf-start` looks under the project's own kit, and finds no conversation or an older one.

**Started it with the wrong kit?** When the right kit has no conversation, `wf-start` looks in your other kits. If it finds one there, it shows two commands. One goes on with it in the kit it's in. The other copies it to the right kit and goes on there. Quit the conversation with `/exit` first. The copy goes to the Claude account of the right kit, so check that this project's text may go there.

If Claude Code answers "No conversation found with session ID", nothing had been said in that conversation yet, for example because you typed `/clear` and then `/exit`. Start fresh, without `--resume`.

After a long break, Claude Code may ask "Resume this conversation?". Choose **Resume**. If it offers **Resume from summary** instead, you can take that too. It uses less of your Claude plan, but Claude then works from a summary of the conversation.

For [the expert](#ask-an-expert), run `wf-start coderay --expert --resume --here`. Leave the subject out, since the conversation already has one.

**In a pdlc session, the left arrow and `/bg` do nothing.** That's on purpose. In other Claude Code sessions they move the session to the background, and a helper that moved there would lose its limits. A helper has lost them if it was moved before you got this update, or if someone started it by hand in another way and then moved it. Type `/stop` in it to stop it. If Claude Code then shows a list of sessions, press Ctrl+C twice to leave it. Then, in the same window, start it again:

- The coordinator: `wf-start coderay --resume --here`
- The expert: `wf-start coderay --expert --resume --here`
- The inbox: `wf-start --inbox --here`

The advisor and the builders are the coordinator's to restart, so ask it.

## Move a project to another computer

Copying the project's folder isn't enough. The rules, the decisions and the conversation are kept somewhere else. `wf-pull` brings everything.

The new computer needs pdlc, and it must be able to reach the old one over the network. [Setup](setup.md#moving-a-project-to-another-machine) has the details, so ask whoever set up pdlc for you, and ask for the old computer's name too. Then:

1. On the **new** computer, run this in any terminal, with your own project's name and the old computer's name:

   ```sh
   wf-pull coderay --from old-laptop --start
   ```

2. It asks the coordinator on the old computer to write everything down. If a session there has a question for you, `wf-pull` tells you. Answer it on the old computer.
3. It shows which sessions are open and asks whether to close them. If one of them isn't the project's own, it stops before that and names it. Close that one yourself and run the command again. If you keep a task list, the question may say that it also sends that list, with the changes of your other projects. Type `y`. Then it copies the project and opens the coordinator on the new computer. If the project was on that computer before, the coordinator's old session may still be there, and you see which command to run in it.

From then on, use the project on the new computer only. The old copy stays where it was, and two coordinators on one project get in each other's way.

If `wf-pull` stops, it says why and what to do. You can stop it yourself with Ctrl+C. Then run the same command again to go on. If the project was already on the new computer, it keeps that copy next to the new one, with `.before-pull` at the end of its name. If a private folder may be in that copy, it tells you how to protect it. To see what it would copy, add `--dry-run`. Nothing is copied then. The real run checks more, so it can still stop.

## Get a task done

1. **Tell the coordinator to begin.** For example, `Start task 12.` It gets the instructions from the advisor, then starts a builder and passes them on.
2. **Leave it to work.** Check the coordinator's session now and then for questions.
3. **Answer questions.** They come one at a time, with a recommendation first. If one isn't clear, type `Explain that in plain English.`
4. **Say yes or no to the push.** The builder has finished and wants its work reviewed.
5. **Say yes or no to the merge.** The advisor has said the change is ready, and the checks have passed. Your yes adds it to your project. Claude Code may then show the merge command and ask you once more. Check that it names the pull request you agreed to, then choose Yes. If you didn't agree to a merge, press Esc. Don't type `no`: pressing Enter after it chooses Yes.

Before you say yes to a merge, you can ask the coordinator:

- `What does this change, in plain English?`
- `What did the advisor find?`
- `What could go wrong?`

## Ask an expert

Your project may be about something you don't know well. Then it's hard to answer the advisor's questions. An expert can help you first. It tells you what there is to decide, what people usually do, and how sure that is.

Your project must be set up first. If it holds anything private, read the warning at the end of this part before you start. Then, in any terminal, run this with your own project's name and subject:

```sh
wf-start coderay --expert "color contrast"
```

It opens in Rex and searches the web for a few minutes. Then it lists the decisions the subject will bring up, with what people usually do for each. Claude Code may ask you before it opens a page, so look in now and then. If you have only one question, add `--prompt "How much contrast is enough?"`.

You can ask it anything about the list, such as:

- `Explain the second one in plain English.`
- `What would you choose, and why?`
- `Where did you read that?`

To ask about another subject, type it in the same session. Running the command again only takes you back there, and doesn't send the new subject.

Each thing it tells you has one of three labels:

- **Established practice:** good sources agree, or one with real authority says so, such as an official standard. It shows you where.
- **Judgment:** its own view, or good sources disagree.
- **Not verified:** it couldn't check this. Be careful with it.

Nothing counts until you decide it. The expert keeps a short list, where each item is "Open" until you say what you want. Tell it, for example, `I decided the first one: use the usual practice.` Numbers it gives are suggestions too.

To add the list to your project, ask the coordinator. If something you decided changes a task, tell the coordinator that too.

The advisor can ask the expert a question as well. It tells you when it did, and what came back.

**Don't use the expert on a project where a private word in a web search is not acceptable.** It's told to leave out names and never to copy text from your project, but nothing stops a search that gets this wrong. A method named after a person, such as Cohen's kappa, may be in a search. The name of anyone connected with your project may not. Its searches may say in general words who your project is for, or how it's used. Several such facts together can hint at your project. If that's not OK, don't use it there. [Setup](setup.md#optional-the-expert) says how to keep the advisor from using it too.

## See what every project needs

With several projects, it's easy to miss a question. The inbox checks them all for you. Someone has to [set it up](setup.md#optional-the-inbox) once. Then, in any terminal, run:

```sh
wf-start --inbox
```

It opens in Rex and answers `What needs me?` right away: one short list, most urgent first, with the session to go to for each item. Later, run the same command to go back to it, and ask again. You can ask:

- `What needs me?`
- `What about coderay?` for everything open in one project

The inbox only reads. It can't answer a question or approve anything for you, so go to the session it names and answer there. It also tells you what it couldn't see. For example, it doesn't read the screens of projects you haven't opened to it.

## If something looks wrong

- **You don't know what's going on.** Ask the coordinator, `What is running, and what do you need from me?`
- **You change your mind.** Tell the coordinator to stop. Work that hasn't been merged isn't part of your project.
- **The coordinator says it's due for a restart.** This is normal in long sessions. It saves its notes first. Type `/exit` to quit Claude. In the same window, run `wf-start coderay --here`, with your own project's name. See [Restart the coordinator](#restart-the-coordinator).
- **You see FAIL, NOT BLOCKED or ERROR** when a session starts. A safety check didn't pass. Don't go on until it's fixed. [Setup, step 5](setup.md#5-check) explains the check.
- **Every command is refused.** The message says what is wrong, and usually how to fix it. Make the fix in a plain terminal, since the helpers can't.

## Good to know

- **AI makes mistakes, and so can the AI that reviews it.** Your yes is the last check, so ask until you're sure.
- **The folder protection is a safety net.** It blocks commands that name a private folder. It can't stop every program that might open one.
- **Several helpers use more of your Claude plan** than one chat does.
