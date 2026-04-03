import pystray
from PIL import Image
import threading
import sys

class JarvisTray:
    def __init__(self, icon_path, on_quit):
        self.icon_path = icon_path
        self.on_quit = on_quit
        
        # Load icon
        image = Image.open(self.icon_path)
        
        # Define menu
        menu = pystray.Menu(
            pystray.MenuItem("Jarvis: Online", lambda: None, enabled=False),
            pystray.MenuItem("Quit", self.quit_action)
        )
        
        # Create icon
        self.icon = pystray.Icon("Jarvis", image, "Jarvis", menu)

    def set_status(self, status):
        """Update the tooltip based on core state."""
        self.icon.title = f"Jarvis — {status}"

    def quit_action(self, icon, item):
        self.icon.stop()
        if self.on_quit:
            self.on_quit()
        # Do NOT call sys.exit() here - this runs in a background thread
        # and causes exit code 1. Let the on_quit callback handle shutdown.

    def run(self):
        # Run the icon in the main thread (pystray block)
        self.icon.run()

    def run_detached(self):
        # Run in a separate thread
        threading.Thread(target=self.run, daemon=True).start()

if __name__ == "__main__":
    # Test
    path = r"C:\Users\anil2\.gemini\antigravity\brain\2a50329f-f93c-4a79-9a1e-b18168f135c8\jarvis_icon_prime_1772884721248.png"
    tray = JarvisTray(path, lambda: print("Quitting..."))
    tray.run()
