import cv2
import os
import sys
from pathlib import Path


def pick_frames(video_path: str, output_dir: str | None = None):
    video_file = Path(video_path)
    if not video_file.exists():
        print(f"Error: File not found -> {video_path}")
        sys.exit(1)

    cap = cv2.VideoCapture(str(video_file))
    if not cap.isOpened():
        print(f"Error: Could not open video -> {video_path}")
        sys.exit(1)

    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    out_path = Path(output_dir) if output_dir else Path(f"{video_file.stem}_frames")
    out_path.mkdir(parents=True, exist_ok=True)

    window_name = f"Frame Picker - {video_file.name}"
    cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)
    # Resize display window to fit comfortably on screen while saving full-res originals
    display_w = min(width, 1280)
    display_h = int(height * (display_w / width))
    cv2.resizeWindow(window_name, display_w, display_h)

    current_idx = 0
    saved_count = 0

    def on_trackbar(val):
        nonlocal current_idx
        current_idx = val

    cv2.createTrackbar("Frame", window_name, 0, max(total_frames - 1, 1), on_trackbar)

    print(f"\nLoaded: {video_file.name} ({width}x{height} @ {fps:.2f} FPS, {total_frames} frames)")
    print(f"Saving full-resolution PNGs to: {out_path.resolve()}\n")
    print("Controls:")
    print("  [S] or [SPACE] : Save current frame")
    print("  [D] or [.]     : Next frame (+1)")
    print("  [A] or [,]     : Previous frame (-1)")
    print("  [W]            : Jump forward 1 second")
    print("  [X]            : Jump backward 1 second")
    print("  [Q] or [ESC]   : Quit\n")

    last_rendered_idx = -1
    raw_frame = None

    while True:
        if current_idx != last_rendered_idx:
            cap.set(cv2.CAP_PROP_POS_FRAMES, current_idx)
            ret, frame = cap.read()
            if ret:
                raw_frame = frame
                last_rendered_idx = current_idx
                cv2.setTrackbarPos("Frame", window_name, current_idx)

        if raw_frame is not None:
            # Draw HUD overlay only on the preview copy, keeping raw_frame untouched
            preview = raw_frame.copy()
            timestamp = current_idx / fps
            hud = f"Frame: {current_idx}/{total_frames - 1} | Time: {timestamp:.2f}s | Saved: {saved_count}"
            cv2.rectangle(preview, (12, 12), (620, 48), (0, 0, 0), -1)
            cv2.putText(preview, hud, (20, 36), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 180), 2)
            cv2.imshow(window_name, preview)

        key = cv2.waitKey(20) & 0xFF

        if key in (ord("q"), 27):  # Q or ESC
            break
        elif key in (ord("s"), 32) and raw_frame is not None:  # S or Space
            timestamp = current_idx / fps
            filename = f"{video_file.stem}_f{current_idx:05d}_{timestamp:.2f}s.png"
            save_file = out_path / filename
            cv2.imwrite(str(save_file), raw_frame)
            saved_count += 1
            print(f"Saved -> {save_file}")
        elif key in (ord("d"), ord(".")):  # Next frame
            current_idx = min(current_idx + 1, total_frames - 1)
        elif key in (ord("a"), ord(",")):  # Previous frame
            current_idx = max(current_idx - 1, 0)
        elif key == ord("w"):  # +1 second
            current_idx = min(current_idx + int(round(fps)), total_frames - 1)
        elif key == ord("x"):  # -1 second
            current_idx = max(current_idx - int(round(fps)), 0)

        # Exit cleanly if user closes the window with the mouse
        if cv2.getWindowProperty(window_name, cv2.WND_PROP_VISIBLE) < 1:
            break

    cap.release()
    cv2.destroyAllWindows()
    print(f"\nDone! Extracted {saved_count} image(s) to '{out_path}'.")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python frame_picker.py <path_to_video> [optional_output_folder]")
        sys.exit(1)
    pick_frames(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)