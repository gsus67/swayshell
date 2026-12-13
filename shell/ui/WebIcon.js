.pragma library

function local(icon) {
    return typeof icon?.source === "string" && icon.source.startsWith("file:///");
}

function select(icon, lightTheme) {
    if (!local(icon))
        return null;
    if (icon.tone !== "dark" && icon.tone !== "light")
        return icon;
    const tone = lightTheme ? "dark" : "light";
    const variant = icon.variants?.[tone];
    return variant?.tone === tone && local(variant) ? variant : icon;
}
