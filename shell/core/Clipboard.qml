pragma Singleton
import Quickshell

// Keeps the Quickshell clipboard behind core, so modules do not import Quickshell.
Singleton {
    function copy(text: string): void {
        Quickshell.clipboardText = text;
    }
}
