import sys
import os
from PyQt6.QtWidgets import QWidget, QLabel
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QPixmap, QTransform, QImage, QColor
from PIL import Image

class GlowBar(QWidget):
    # Signals for thread-safe communication from voice loop
    toggle_visible = pyqtSignal(bool, bool) # (visible, energetic)
    state_signal = pyqtSignal(str) # (state_name)

    def __init__(self, icon_path):
        super().__init__()
        self.icon_path = icon_path
        
        # Window Setup
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | 
                           Qt.WindowType.WindowStaysOnTopHint | 
                           Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        
        # Dimensions
        self.size_px = 300
        self.setFixedSize(self.size_px, self.size_px)
        
        # UI Elements
        self.label = QLabel(self)
        self.label.setFixedSize(self.size_px, self.size_px)
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        
        # Load and clean the image
        self.original_pixmap = self._load_and_clean_pixmap()
        
        # Aura Glow Effect (High-Fidelity)
        from PyQt6.QtWidgets import QGraphicsDropShadowEffect
        from PyQt6.QtGui import QColor
        self.glow_effect = QGraphicsDropShadowEffect()
        self.glow_effect.setBlurRadius(25)
        # "Arc Blue" - Bright whitish cyan-blue
        self.glow_effect.setColor(QColor(65, 105, 225)) 
        self.glow_effect.setOffset(0, 0)
        self.label.setGraphicsEffect(self.glow_effect)
        
        # Animation State
        self.angle = 0
        self.rotation_speed = 4 # Slightly faster base speed ("less slow")
        self.is_active = False
        self.pulse_val = 25
        self.pulse_dir = 1
        self.pulse_speed = 0.4
        
        # Connect signals
        self.toggle_visible.connect(self._handle_visibility)
        self.state_signal.connect(self.set_ui_state)
        
        # Timer for 60FPS animation
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_animation)
        self.timer.start(16)
        
        self._center_on_screen()
        self.hide()

    async def _handle_visibility(self, visible, energetic):
        # Legacy support
        self.is_active = visible
        self.rotation_speed = 20 if energetic else 4
        if visible: self.show()
        else: self.hide()

    def set_ui_state(self, state):
        """Step 5: Pure Animation Renderer State Control."""
        self.is_active = True
        self.show()
        
        if state == "LISTENING":
            self.rotation_speed = 25 # Energetic
            self.pulse_speed = 1.0
        elif state == "THINKING":
            self.rotation_speed = 2 # Slow/Pulse
            self.pulse_speed = 0.5
        elif state == "SPEAKING":
            self.rotation_speed = 12 # Waveform-like
            self.pulse_speed = 2.0 # Fast Pulse
        elif state == "DORMANT":
            self.rotation_speed = 1 # Very slow
            self.pulse_speed = 0.2 # Barely pulsing
            self.glow_effect.setColor(QColor(0, 191, 255)) # Deep Sky Blue
        elif state == "IDLE":
            self.is_active = False
            self.hide()

    def _center_on_screen(self):
        from PyQt6.QtWidgets import QApplication
        screen = QApplication.primaryScreen().geometry()
        x = (screen.width() - self.width()) // 2
        y = screen.height() - self.height() - 40
        self.move(x, y)

    def _load_and_clean_pixmap(self):
        """Pure loading of the image to preserve all details."""
        if not os.path.exists(self.icon_path):
            print(f"ERROR: Icon not found at {self.icon_path}")
            return QPixmap()

        img = Image.open(self.icon_path).convert("RGBA")
        
        # Simply resize for High-Res crispness without touching pixels
        # Use a slightly larger size for better "Arc Detail"
        target_size = 200
        img = img.resize((target_size, target_size), Image.Resampling.LANCZOS)
        
        img_data = img.tobytes("raw", "RGBA")
        qimage = QImage(img_data, img.size[0], img.size[1], QImage.Format.Format_RGBA8888)
        return QPixmap.fromImage(qimage)

    def update_animation(self):
        if self.is_active and not self.original_pixmap.isNull():
            # 1. Handle Rotation State
            self.angle = (self.angle + self.rotation_speed) % 360
            
            # 2. PRO-FIX FOR DRIFTING: Use QPainter to draw on a FIXED size canvas
            # This prevents the label from shifting when the rotated bounding box changes size
            canvas = QPixmap(self.size())
            canvas.fill(Qt.GlobalColor.transparent)
            
            from PyQt6.QtGui import QPainter
            painter = QPainter(canvas)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            
            # Move painter to center of canvas, rotate, and draw it
            painter.translate(self.width() / 2, self.height() / 2)
            painter.rotate(self.angle)
            # Draw the icon offset so its center is at the painter's origin
            painter.drawPixmap(
                int(-self.original_pixmap.width() / 2), 
                int(-self.original_pixmap.height() / 2), 
                self.original_pixmap
            )
            painter.end()
            
            # Apply to label (always same size now)
            self.label.setPixmap(canvas)
            
            # 3. Pulsing Aura Glow (Step 5: Pulse animation)
            self.pulse_val += self.pulse_dir * self.pulse_speed
            if self.pulse_val > 65 or self.pulse_val < 15:
                self.pulse_dir *= -1
            self.glow_effect.setBlurRadius(self.pulse_val)
            
        elif not self.is_active:
             self.label.clear()

    def show_event(self, event):
        # Override to ensure start state
        super().show()

    def start(self):
        pass # App loop in main.py
