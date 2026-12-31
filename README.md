# pdlc

**Build software with a small team of AI helpers, and keep the final say.**

pdlc is an add-on for [Claude Code](https://code.claude.com/docs/en/overview), Anthropic's AI coding tool. Instead of one AI doing everything, you get three, each with its own job:

- **The coordinator** runs the work. It's the one you talk to most.
- **The builder** writes the code, one task at a time.
- **The advisor** writes the instructions for each task, and reviews the builder's work.

Two more are there if you want them: an expert and an inbox. See [Two optional helpers](#two-optional-helpers).

They all run side by side in [Rex](https://www.superlogical.com/rex), a terminal app that pdlc needs. The coordinator uses it to start the advisor and the builder, give them work and read their replies. You can open any of them to see what it's doing.

You decide what gets built. Nothing is added to your project until you say yes.

## Why use it?

One AI working alone can write code quickly. It can also miss its own mistakes, lose track of a long project, or change things you didn't ask for. pdlc is built to guard against that:

- **Someone else checks the work.** The advisor reviews every change. The builder never approves its own.
- **You stay in charge.** You're asked before work is sent for review, and again before it becomes part of your project.
- **It remembers.** Progress and decisions are written down, so a new session can pick up where the last one stopped.
- **It helps keep private folders private.** You can mark folders that no AI should open, and commands that name them are blocked. This is a safety net, not a lock.

## Use it with skills you choose

pdlc is a workflow. It sets who does what, when work gets reviewed, and when you're asked. It isn't a spec-driven development framework. It works from [three files you give it](docs/user-guide.md#before-your-first-task): a description of what you're building, a list of tasks, and a plan.

Skills are instructions that Claude follows for one kind of work, such as writing specs, code or tests. pdlc doesn't include any, so you add them yourself. I use it with Addy Osmani's [agent-skills](https://github.com/addyosmani/agent-skills), which covers specs, planning, testing and code review. The builder and the advisor use the skills installed in the same Claude Code setup as pdlc. Another set should work too, if it covers specs, building in small steps, writing tests first and code review.

## When should you use it?

It's a good fit when:

- you're building something on your own, over many tasks
- your project is on GitHub
- you want every change reviewed, and want to approve it yourself

It's more than you need for a quick script or a one-time fix. One person runs it and gives the final yes. If your team also approves changes, you can set GitHub to require their approvals before a merge.

## What is it like to use?

You mostly answer questions. A typical task goes like this:

> **You:** Start task 12, the password reset page.
>
> **Coordinator:** Started. I'll tell you when the builder needs you.
>
> **Coordinator:** The builder is done and its tests pass. I recommend sending it for review. OK?
>
> **You:** Yes.
>
> **Coordinator:** The advisor found one problem, and the builder fixed it. It's ready now, and all checks pass. Should I add it to the project?
>
> **You:** Yes.

## Two optional helpers

You start these yourself, in a terminal, when you want them.

**The expert** helps with a subject you don't know well. It searches the web and tells you what there is to decide, what people usually do, and how sure that is. You still decide.

**Don't use it on a project where a private word in a web search is not acceptable.** The advisor can ask the expert a question too, so [see how to turn that off](docs/setup.md#optional-the-expert) for such a project.

If that's fine for your project, run this with your own project's name and subject:

```sh
wf-start coderay --expert "color contrast"
```

See [how to use it](docs/user-guide.md#ask-an-expert).

**The inbox** helps when you have several projects. It shows what each one needs from you, in one list, most urgent first. [Set it up](docs/setup.md#optional-the-inbox) once. After that, run:

```sh
wf-start --inbox
```

See [how to use it](docs/user-guide.md#see-what-every-project-needs).

## Where to go next

- **[User guide](docs/user-guide.md):** how to use it day to day, in plain language.
- **[Setup](docs/setup.md):** how to install it. You do this once per computer, and it takes some comfort with the command line. After that, the coordinator sets up each project with you.
- **[Reference](docs/reference.md):** what each part does, and the project settings.
- **[Design](SPEC.md):** how it works inside, and why.
- **[Development](docs/development.md):** how to work on pdlc itself.
- **[pdlc-evals](https://github.com/malston/pdlc-evals):** a separate project that tests pdlc. It starts the real coordinator in a made-up project and checks what it does after a restart. The builder and the advisor have no tests there yet.

## License

MIT. See [LICENSE](LICENSE).
