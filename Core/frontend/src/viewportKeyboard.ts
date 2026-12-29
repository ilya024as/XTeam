/**
 * Keyboard detection for the capsule WebView.
 *
 * `visualViewport.height < window.innerHeight` looks like the obvious check,
 * but with an adjust-resize WebView both shrink together, so the keypad went
 * undetected and the fixed bottom bar covered the composer. Comparing against
 * the tallest viewport seen so far works in both modes. A width change means
 * rotation, which is not a keyboard.
 */

export type ViewportReading = { width: number; height: number };

export type KeyboardState = { baseline: ViewportReading; open: boolean };

/** Height drop that can only be the keypad, not a small layout reflow. */
const KEYBOARD_DROP_PX = 120;
/** Width change that means the device rotated. */
const ROTATION_WIDTH_PX = 40;

export function nextKeyboardState(
  previous: KeyboardState,
  reading: ViewportReading,
): KeyboardState {
  if (
    previous.baseline.height === 0 ||
    previous.baseline.width === 0 ||
    Math.abs(reading.width - previous.baseline.width) > ROTATION_WIDTH_PX
  ) {
    return { baseline: { ...reading }, open: false };
  }
  const baseline =
    reading.height > previous.baseline.height
      ? { ...previous.baseline, height: reading.height }
      : previous.baseline;
  return {
    baseline,
    open: baseline.height - reading.height > KEYBOARD_DROP_PX,
  };
}
