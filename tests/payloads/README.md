UserPromptSubmit payloads in the shape the hook receives them (key set and prompt prefixes captured live on
2026-12-05 with a dump hook; bodies replaced). The transcript renders a hand-back as "Another Claude session sent a
message:", the hook gets `<agent-message from=…>`: a test fed the transcript form passed while the hook leaked.
`typed.json` is the human prompt every hook must still act on. A new machine-prompt form → capture it, add a file.
No slash-command payload was captured: a slash command is typed by a person, so no hook skips it.
