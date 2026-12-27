.pragma library

function local(icon) {
    return typeof icon?.source === "string" && icon.source.startsWith("file:///");
}

// One image per icon: the monochrome ones are inked with the text colour of the theme (IconImage).
function select(icon) {
    return local(icon) ? icon : null;
}
