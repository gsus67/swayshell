// Keep absent numbered workspaces clickable without inventing I3 objects.
function buttons(workspaces, count, screenName) {
    count = Number.isInteger(count) && count >= 1 && count <= 10 ? count : 5;
    const localWorkspaces = workspaces.filter(workspace => workspace.monitor?.name === screenName);
    const entries = [];
    const selected = [];
    for (let number = 1; number <= count; ++number) {
        const matches = localWorkspaces.filter(item => item.number === number);
        // Duplicate numbers can have distinct names. Prefer the focused, then active,
        // then first workspace for the fixed slot; keep the others as named buttons.
        const workspace = matches.find(item => item.focused)
                          ?? matches.find(item => item.active)
                          ?? matches[0] ?? null;
        if (workspace !== null)
            selected.push(workspace);
        entries.push({number: number, workspace: workspace, label: String(number)});
    }
    const extras = localWorkspaces.filter(workspace => !selected.includes(workspace));
    extras.sort((a, b) => a.number - b.number);
    for (const workspace of extras)
        entries.push({number: workspace.number, workspace: workspace, label: workspace.name});
    return entries;
}
