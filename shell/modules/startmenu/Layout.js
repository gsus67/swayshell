// Presentation selection stays independent of palette resolution.
function isEleven(themeName) {
    return themeName === "eleven";
}

if (typeof module !== "undefined") module.exports = {isEleven};
