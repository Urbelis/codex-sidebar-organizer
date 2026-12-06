# Sidebar Organizer privacy policy

The organizer uses the Codex desktop tools to read local chat titles, summaries, activity, and sidebar placement. When a summary is unclear or a chat looks ready to archive, Codex can read the conversation to understand the task and its outcome. Codex processes that content under your existing account and workspace settings.

The organizer's Python helpers run on your computer. They store grouping rules, chat identifiers, titles, placement history, archive suggestions, and short notes so you can review changes and find past decisions. The publisher operates no server for this plugin and receives no chat content, notes, or usage analytics from it.

The default storage directory is `~/.local/state/codex-sidebar-organizer`. If you set `XDG_STATE_HOME`, the organizer uses the `codex-sidebar-organizer` directory under that path. Records stay there until you remove them. Uninstalling the plugin leaves them available for a later installation.

You can ask Codex to show the note for an archive suggestion, dismiss the suggestion, or turn off scheduled grouping. To erase the organizer's local records, stop its scheduled task, ask Codex to show its state directory, and remove that directory. This removes saved notes and rules. Codex manages the original conversations and their sidebar placement separately.

For questions about this policy, use the [project issue tracker](https://github.com/Urbelis/codex-sidebar-organizer/issues). Keep chat content and private notes out of public issues.
