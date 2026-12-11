/* Installed only in the host's private runtime while the guest is attached. */
let touchOwner = null, touchTimeout;
window.undroidTouch = (owner, phase, x, y) => {
    const input = vm.evdev;
    if (!input || !Number.isInteger(x) || !Number.isInteger(y) || x<0 || y<0 || x>=540 || y>=960) return false;
    function releaseTouch() {
        clearTimeout(touchTimeout);
        touchOwner = null;
        input.tabletButton(BTN_LEFT, false);
    }
    if (phase === "down") {
        if (touchOwner !== null) return false;
        touchOwner = owner;
        input.moveTo((x+0.5)/540,(y+0.5)/960);
        input.tabletButton(BTN_LEFT,true);
    } else {
        if (touchOwner !== owner) return false;
        if (phase === "move" || phase === "up") input.moveTo((x+0.5)/540,(y+0.5)/960);
        if (phase === "up" || phase === "cancel") { releaseTouch(); return true; }
        if (phase !== "move" && phase !== "hold") return false;
    }
    clearTimeout(touchTimeout);
    touchTimeout = setTimeout(releaseTouch, 5000);
    return true;
};
