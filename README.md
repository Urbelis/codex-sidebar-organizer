# Codex Sidebar Organizer

Group loose Codex chats into sections you choose. Preview the changes first, then decide which groups Codex can maintain automatically. You approve each archive separately.

## Tell Codex to install it

Paste this into a local Codex desktop chat.

```text
Clone https://github.com/Urbelis/codex-sidebar-organizer into a new folder.
Run python3 install.py from that folder and read the installed SKILL.md.
Show me how you would group my chats. Ask before moving or archiving anything.
```

You need Git, Python 3.11 or later, and a Codex desktop app that can list chats, read conversations, and manage sidebar sections. The desktop workflow was tested on macOS. The Python helpers use the standard library.

## Before and after

![Before, five chats share one list. After, Fix CSV date parsing and Add CSV import tests sit under CSV importer. Plan a Kyoto weekend and Compare Kyoto rail passes sit under Kyoto trip. Choose a keyboard stays ungrouped.](assets/sidebar-before-after.png)

These five chat titles are fictional. The organizer suggests section names from your own chats. In this example, the import bug and its tests belong together. The keyboard question has no related chat, so it stays where it is.

Once you like the preview, you can give Codex a standing instruction.

> Use those sections for clear matches. Group new chats daily at 9 a.m. my time. Show me archive suggestions and ask before archiving each chat.

<details>
<summary>Install from a terminal</summary>

```sh
git clone https://github.com/Urbelis/codex-sidebar-organizer.git
cd codex-sidebar-organizer
python3 install.py
```

Open a new local chat in Codex and ask it to use `$codex-sidebar-organizer` to preview your sidebar.

</details>

## Archive and recall

The default archive review looks at up to ten chats per run after thirty days of inactivity. Codex reads the conversation to see whether the work finished. Pins, manually placed chats, project chats, and chats used by automations are protected.

For each archive suggestion, you can read the reason and proposed note. If you approve that chat, the organizer saves the note and its original placement, then reads them back before archiving. To find the work later, ask in a local Codex chat.

> Use $codex-sidebar-organizer to find my saved archive note about the CSV importer.

The notes and placement history live in a private local directory. Codex reads the conversations through its usual desktop tools. The repository contains the skill, Python helpers, and tests. Your own section names, chat records, and notes are created on your machine.

## Tests

```sh
python3 -m unittest discover -s tests
```

Released under the [MIT License](LICENSE).
