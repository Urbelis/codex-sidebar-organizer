# Codex Sidebar Organizer

Preview how Codex would group your chats by topic. Choose the sections you want and turn on scheduled grouping. Codex then files new chats automatically when the topic is clear.

When Codex suggests archiving a finished chat, it shows you the exact note it will save. You decide whether to archive that chat. If you approve, Codex saves and checks the note before archiving. You can search the note later to find what you decided.

<picture>
  <source media="(max-width: 640px)" srcset="assets/sidebar-diagram-mobile.webp">
  <img src="assets/sidebar-diagram.webp" alt="Before grouping, five chats share one list. After grouping, two are in CSV importer, two are in Kyoto trip, and Choose a keyboard stays ungrouped.">
</picture>

## Install the plugin

Add the project's GitHub marketplace and install the plugin with the Codex CLI.

```sh
codex plugin marketplace add Urbelis/codex-sidebar-organizer
codex plugin add codex-sidebar-organizer@urbelis-plugins
```

In a new local Codex desktop chat, select **Urbelis Sidebar Organizer** and ask, “Show me how you would group my chats.” The first run gives you a preview. Choose a schedule if you want Codex to maintain those groups.

## Tell Codex to install it

Paste this into a local Codex desktop chat.

```text
Clone https://github.com/Urbelis/codex-sidebar-organizer into a new folder.
Run python3 install.py from that folder and read the installed SKILL.md.
Show me how you would group my chats. Ask before moving or archiving anything.
```

You need Git, Python 3.11 or later, and a Codex desktop app that can list chats, read conversations, and manage sidebar sections. The desktop workflow was tested on macOS. The Python helpers use the standard library.

Once you like the preview, you can give Codex a standing instruction.

> Group new chats that clearly fit those sections every day at 9 a.m. my time. When you suggest an archive, show me the note you plan to save and wait for my approval.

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

Each suggestion includes the reason for archiving and a short note with details worth keeping, such as a decision, a command, or a link to the finished work. If the chat or note changes before you approve, Codex shows you a fresh proposal. To find a saved note later, ask in a local Codex chat.

> Use $codex-sidebar-organizer to find my saved archive note about the CSV importer.

The organizer saves each approved note and the chat’s original sidebar location in a private directory on your computer. See the [privacy policy](PRIVACY.md) for what it stores and how to remove it.

## Tests

```sh
python3 -m unittest discover -s tests
```

Released under the [MIT License](LICENSE).
