# Codex Sidebar Organizer

Turn a long Codex sidebar into sections you choose. Ask for a preview, review the suggested groups, and let Codex file future chats that clearly belong in them. You decide which chats to archive.

For example, “Fix a flat tire” and “Adjust a bike saddle” can go in a Cycling section. An old chat that ends with an unanswered question stays open. For a finished chat, the organizer can show you an archive suggestion and the note it plans to keep.

## Try it

You need Python 3.11 or later and the Codex desktop app with tools to list chats, read conversations, and manage sidebar sections. The desktop workflow was tested on macOS. The Python helpers use the standard library.

To install through Codex, paste this request into a local chat.

> Install the skill from https://github.com/Urbelis/codex-sidebar-organizer with its Python installer.

You can also install it from a terminal.

```sh
git clone https://github.com/Urbelis/codex-sidebar-organizer.git
cd codex-sidebar-organizer
python3 install.py
```

Open a new local chat in Codex and paste this request.

> Use $codex-sidebar-organizer to preview groups for my sidebar. Suggest section names based on my chats and show me what would move.

The first run is a preview. Once you like the groups, you can ask Codex to apply them and set a schedule.

> Use those sections for clear matches. Group new chats daily at 9 a.m. my time. Show me archive suggestions and ask before archiving each chat.

## Archive and recall

The default archive review looks at up to ten chats per run after thirty days of inactivity. Codex reads the conversation to see whether the work finished. Pins, manually placed chats, project chats, and chats used by automations are protected.

For each archive suggestion, you can read the reason and proposed note. If you approve that chat, the organizer saves the note and its original placement, then reads them back before archiving. To find the work later, ask in a local Codex chat.

> Use $codex-sidebar-organizer to find my saved archive note about the bike repair.

The notes and placement history live in a private local directory. Codex reads the conversations through its usual desktop tools. The repository contains the skill, Python helpers, and tests. Your own section names, chat records, and notes are created on your machine.

## Tests

```sh
python3 -m unittest discover -s tests
```

Released under the [MIT License](LICENSE).
