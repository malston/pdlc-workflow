# Project rules

The pdlc SessionStart hook prints this file into every session in this project: at start, on resume, after /clear and after compaction. Keep it under 9,000 characters; past that the hook prints only a line pointing here. List only the hard rules that hold for every session in this project. The generic workflow rules live in the pdlc agents.

- <rule>
