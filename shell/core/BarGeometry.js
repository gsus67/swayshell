function vertical(position) {
    return position === "left" || position === "right";
}

function clamp(value, limit) {
    return Math.max(0, Math.min(value, limit));
}

// The anchor is measured in screen coordinates: along follows the bar,
// and edge is the inner edge plus the gap to the panel.
function panelRect(position, along, edge, screen, preferred, centered) {
    const side = vertical(position);
    const trailing = position === "right" || position === "bottom";
    const crossSize = side ? screen.width : screen.height;
    const boundary = clamp(edge, crossSize);
    const available = trailing ? boundary : crossSize - boundary;
    const width = clamp(preferred.width, !centered && side ? available : screen.width);
    const height = clamp(preferred.height, !centered && !side ? available : screen.height);

    if (centered)
        return {x: (screen.width - width) / 2, y: (screen.height - height) / 2, width, height};
    if (side)
        return {x: trailing ? boundary - width : boundary,
                y: clamp(along - height / 2, screen.height - height), width, height};
    return {x: clamp(along - width / 2, screen.width - width),
            y: trailing ? boundary - height : boundary, width, height};
}
