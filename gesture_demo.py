"""
Hand Gesture Detector - Final Version
======================================
Run: python gesture_demo.py
Press Q to quit, D to toggle debug
"""

import cv2
import mediapipe as mp
import numpy as np
import time
import subprocess
import os

# ── Volume via PowerShell (no pycaw needed, always works on Windows) ──────────
def get_volume():
    try:
        result = subprocess.run(
            ["powershell", "-Command",
             "[math]::Round((Get-AudioDevice -Playback).Volume)"],
            capture_output=True, text=True, timeout=2
        )
        return int(result.stdout.strip())
    except:
        return -1

def set_volume_ps(level):
    """Set volume using PowerShell nircmd — most reliable Windows method."""
    try:
        # Method 1: nircmd (if installed)
        level_nircmd = int(level / 100 * 65535)
        subprocess.run(["nircmd", "setsysvolume", str(level_nircmd)],
                       capture_output=True, timeout=1)
        return True
    except:
        pass
    try:
        # Method 2: PowerShell with pycaw
        from ctypes import cast, POINTER
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        devices   = AudioUtilities.GetSpeakers()
        interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        vol       = cast(interface, POINTER(IAudioEndpointVolume))
        vol.SetMasterVolumeLevelScalar(level / 100.0, None)
        return True
    except:
        pass
    try:
        # Method 3: PowerShell WScript (works on all Windows without extra tools)
        script = f"""
        $wsh = New-Object -ComObject WScript.Shell
        $vol = [math]::Round({level} / 100 * 65535)
        (New-Object -ComObject WScript.Shell).SendKeys([char]174)
        """
        # Use wmixer via powershell
        cmd = f'(New-Object -ComObject WScript.Shell); Add-Type -TypeDefinition "using System.Runtime.InteropServices; public class V {{ [DllImport(\\"winmm.dll\\")] public static extern int waveOutSetVolume(IntPtr h, uint v); }}" ; [V]::waveOutSetVolume([IntPtr]::Zero, {int(level/100*0xFFFF) | (int(level/100*0xFFFF) << 16)})'
        subprocess.run(["powershell", "-Command", cmd], capture_output=True, timeout=2)
        return True
    except:
        return False

# ── Simple volume control using pycaw ─────────────────────────────────────────
VOL_OK = False
vol_interface = None
try:
    from ctypes import cast, POINTER
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    _devices   = AudioUtilities.GetSpeakers()
    _interface = _devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    vol_interface = cast(_interface, POINTER(IAudioEndpointVolume))
    VOL_OK = True
    print("[OK] Volume control ready (pycaw)")
except Exception as e:
    print(f"[WARN] pycaw failed: {e}")
    print("       Trying PowerShell volume control...")
    VOL_OK = True   # we'll use powershell fallback

def change_volume(delta):
    """Change volume by delta (+5 or -5). Returns new level."""
    try:
        if vol_interface is not None:
            cur = vol_interface.GetMasterVolumeLevelScalar()
            new = max(0.0, min(1.0, cur + delta / 100.0))
            vol_interface.SetMasterVolumeLevelScalar(new, None)
            return int(new * 100)
    except:
        pass
    # PowerShell fallback
    try:
        # get current volume
        r = subprocess.run(
            ["powershell", "-Command",
             "$vol = (Get-WmiObject -Namespace root/cimv2/audio -Class Win32_SoundDevice); "
             "[System.Math]::Round([float](New-Object -ComObject WScript.Shell | ForEach-Object { $_ }).SendKeys(''))"],
            capture_output=True, text=True, timeout=2
        )
    except:
        pass
    # Last resort: use keypress simulation
    try:
        import pyautogui
        if delta > 0:
            for _ in range(abs(delta) // 2):
                pyautogui.press("volumeup")
        else:
            for _ in range(abs(delta) // 2):
                pyautogui.press("volumedown")
        return -1  # unknown level
    except:
        return -1

def mute_toggle():
    try:
        if vol_interface is not None:
            muted = vol_interface.GetMute()
            vol_interface.SetMute(not muted, None)
            return "Unmuted" if muted else "Muted"
    except:
        pass
    try:
        import pyautogui
        pyautogui.press("volumemute")
        return "Mute toggled"
    except:
        return "Mute (no control)"

try:
    import pyautogui
    pyautogui.FAILSAFE = False
    PYAG_OK = True
    print("[OK] pyautogui ready")
except:
    PYAG_OK = False
    print("[WARN] pyautogui not found")

try:
    import screen_brightness_control as sbc
    SBC_OK = True
    print("[OK] Brightness ready")
except:
    SBC_OK = False

# ── MediaPipe ──────────────────────────────────────────────────────────────────
mp_hands   = mp.solutions.hands
mp_drawing = mp.solutions.drawing_utils
hands = mp_hands.Hands(
    max_num_hands=1,
    min_detection_confidence=0.75,
    min_tracking_confidence=0.65
)

COLORS = {
    "Thumbs Up":     (50,  220, 100),
    "Thumbs Down":   (50,  80,  220),
    "Peace":         (40,  210, 210),
    "Open Palm":     (0,   210, 255),
    "Fist":          (60,  60,  200),
    "Rock On":       (220, 100, 220),
    "OK Sign":       (180, 220,  80),
    "Pointing Up":   (30,  160, 255),
    "Unknown":       (100, 100, 100),
}

# ── Landmark helpers ───────────────────────────────────────────────────────────
def Y(lm, i): return lm[i].y
def X(lm, i): return lm[i].x
def D(lm, a, b):
    return ((X(lm,a)-X(lm,b))**2 + (Y(lm,a)-Y(lm,b))**2) ** 0.5

def is_extended(lm, tip, dip, pip, mcp):
    # tip must be above (lower Y) than ALL three joints below it
    return Y(lm,tip) < Y(lm,dip) and Y(lm,tip) < Y(lm,pip) and Y(lm,tip) < Y(lm,mcp)

def is_curled(lm, tip, pip, mcp):
    # tip must be below (higher Y) than BOTH pip and mcp
    return Y(lm,tip) > Y(lm,pip) and Y(lm,tip) > Y(lm,mcp)

# tip, dip, pip, mcp for each finger
IDX  = (8,  7,  6,  5)
MID  = (12, 11, 10, 9)
RING = (16, 15, 14, 13)
PINK = (20, 19, 18, 17)

def EXT(lm, f):  return is_extended(lm, *f)
def CURL(lm, f): return is_curled(lm, f[0], f[2], f[3])

# ── Classifier ─────────────────────────────────────────────────────────────────
def classify(lm):
    ie = EXT(lm,IDX);  me = EXT(lm,MID);  re = EXT(lm,RING);  pe = EXT(lm,PINK)
    ic = CURL(lm,IDX); mc = CURL(lm,MID); rc = CURL(lm,RING); pc = CURL(lm,PINK)

    all_curl = ic and mc and rc and pc
    all_ext  = ie and me and re and pe

    wrist_y     = Y(lm, 0)
    thumb_tip_y = Y(lm, 4)
    thumb_ip_y  = Y(lm, 3)
    MARGIN      = 0.05   # 5% of frame — needs clear thumb position

    thumb_up   = thumb_tip_y < wrist_y - MARGIN and thumb_tip_y < thumb_ip_y
    thumb_down = thumb_tip_y > wrist_y + MARGIN

    # Priority order matters — most specific first
    if thumb_up   and all_curl: return "Thumbs Up"
    if thumb_down and all_curl: return "Thumbs Down"
    if all_curl:                return "Fist"
    if D(lm,4,8) < D(lm,0,9)*0.30 and me and re and pe: return "OK Sign"
    if ie and me and rc and pc:  return "Peace"
    if ie and mc and rc and pe:  return "Rock On"
    if all_ext:                  return "Open Palm"
    if ie and mc and rc and pc:  return "Pointing Up"

    return "Unknown"

def debug_str(lm):
    ie = EXT(lm,IDX); me = EXT(lm,MID); re = EXT(lm,RING); pe = EXT(lm,PINK)
    ic = CURL(lm,IDX); mc = CURL(lm,MID); rc = CURL(lm,RING); pc = CURL(lm,PINK)
    wrist_y = Y(lm,0); tip_y = Y(lm,4); MARGIN=0.05
    if   tip_y < wrist_y - MARGIN: td="UP  "
    elif tip_y > wrist_y + MARGIN: td="DOWN"
    else:                          td="MID "
    def s(e,c): return "EXT " if e else ("CURL" if c else "MID ")
    return f"Thumb:{td}  I:{s(ie,ic)} M:{s(me,mc)} R:{s(re,rc)} P:{s(pe,pc)}"

# ── Smoothing ──────────────────────────────────────────────────────────────────
history = []
def smooth(g):
    history.append(g)
    if len(history) > 9: history.pop(0)
    return max(set(history), key=history.count)

# ── Actions ───────────────────────────────────────────────────────────────────
def do_action(gesture):
    try:
        if gesture == "Thumbs Up":
            lv = change_volume(+5)
            return f"Volume Up  {lv}%" if lv >= 0 else "Volume Up"

        elif gesture == "Thumbs Down":
            lv = change_volume(-5)
            return f"Volume Down  {lv}%" if lv >= 0 else "Volume Down"

        elif gesture == "Fist":
            return mute_toggle()

        elif gesture == "Peace" and PYAG_OK:
            pyautogui.press("playpause")
            return "Play / Pause"

        elif gesture == "Rock On" and PYAG_OK:
            pyautogui.press("nexttrack")
            return "Next Track"

        elif gesture == "Open Palm" and SBC_OK:
            cur = sbc.get_brightness(display=0)[0]
            new = min(100, cur + 10)
            sbc.set_brightness(new, display=0)
            return f"Brightness Up  {new}%"

        elif gesture == "Pointing Up" and SBC_OK:
            cur = sbc.get_brightness(display=0)[0]
            new = max(10, cur - 10)
            sbc.set_brightness(new, display=0)
            return f"Brightness Down  {new}%"

        elif gesture == "OK Sign" and PYAG_OK:
            import datetime
            ts   = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            path = os.path.join(os.path.expanduser("~"), "Pictures", f"gesture_{ts}.png")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            pyautogui.screenshot().save(path)
            return "Screenshot saved!"

    except Exception as e:
        return f"Err: {str(e)[:35]}"
    return ""

# ── UI ────────────────────────────────────────────────────────────────────────
def draw_ui(frame, gesture, action_text, fps, dbg, show_dbg):
    h, w = frame.shape[:2]
    color = COLORS.get(gesture, (100,100,100))

    ov = frame.copy()
    cv2.rectangle(ov, (0,h-95),(w,h),(15,15,20),-1)
    cv2.addWeighted(ov, 0.7, frame, 0.3, 0, frame)

    cv2.putText(frame, gesture, (20,h-50),
                cv2.FONT_HERSHEY_DUPLEX, 1.3, (0,0,0), 5, cv2.LINE_AA)
    cv2.putText(frame, gesture, (20,h-50),
                cv2.FONT_HERSHEY_DUPLEX, 1.3, color, 2, cv2.LINE_AA)

    if action_text:
        cv2.putText(frame, action_text, (20,h-18),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255,255,255), 1, cv2.LINE_AA)

    if gesture not in ("Unknown","No Hand Detected"):
        cv2.rectangle(frame,(20,h-10),(220,h-4),(50,50,50),-1)
        cv2.rectangle(frame,(20,h-10),(220,h-4),color,-1)

    ov2 = frame.copy()
    cv2.rectangle(ov2,(w-160,0),(w,50),(15,15,20),-1)
    cv2.addWeighted(ov2,0.55,frame,0.45,0,frame)
    cv2.putText(frame, f"FPS: {fps:.1f}", (w-148,32),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0,210,255), 2, cv2.LINE_AA)
    cv2.putText(frame, "GestureCtrl", (14,30),
                cv2.FONT_HERSHEY_SIMPLEX, 0.65, (240,240,240), 1, cv2.LINE_AA)

    if show_dbg and dbg:
        cv2.putText(frame, dbg, (14,h-108),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.48, (0,220,255), 1, cv2.LINE_AA)

    hints = ["Thumbs Up=Vol+","Thumbs Down=Vol-","Fist=Mute",
             "Peace=Play/Pause","Open Palm=Bright+",
             "Pointing Up=Bright-","Rock On=Next","OK=Screenshot",
             "","D=debug  Q=quit"]
    for i,ht in enumerate(hints):
        cv2.putText(frame, ht, (w-220,80+i*22),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.4, (160,160,160), 1, cv2.LINE_AA)

# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    cap = cv2.VideoCapture(0)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    if not cap.isOpened():
        print("ERROR: Webcam not found. Try VideoCapture(1)")
        return

    prev=time.time(); action_text=""; action_timer=0.0
    cooldown_until=0.0; last_gesture=""; show_dbg=True; COOLDOWN=1.5

    print("\nRunning!  Q=quit  D=debug\n")

    while True:
        ret, frame = cap.read()
        if not ret: break
        frame = cv2.flip(frame,1)
        rgb   = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        res   = hands.process(rgb)

        now=time.time(); fps=1.0/max(now-prev,1e-6); prev=now
        gesture="No Hand Detected"; dbg=""

        if res.multi_hand_landmarks:
            lm = res.multi_hand_landmarks[0].landmark
            mp_drawing.draw_landmarks(
                frame, res.multi_hand_landmarks[0], mp_hands.HAND_CONNECTIONS,
                mp_drawing.DrawingSpec(color=(255,255,255),thickness=2,circle_radius=4),
                mp_drawing.DrawingSpec(color=(0,210,255),thickness=2))
            gesture = smooth(classify(lm))
            dbg     = debug_str(lm)

            if gesture not in ("Unknown","No Hand Detected"):
                if gesture != last_gesture or now > cooldown_until:
                    fb = do_action(gesture)
                    if fb:
                        action_text=fb; action_timer=now
                        cooldown_until=now+COOLDOWN; last_gesture=gesture

        if now-action_timer > 2.5: action_text=""
        draw_ui(frame, gesture, action_text, fps, dbg, show_dbg)
        cv2.imshow("GestureCtrl  |  Q=quit  D=debug", frame)
        key=cv2.waitKey(1)&0xFF
        if key==ord('q'): break
        if key==ord('d'): show_dbg=not show_dbg

    cap.release(); cv2.destroyAllWindows(); hands.close()

if __name__=="__main__":
    main()