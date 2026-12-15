import { tokens } from "@connect/design-tokens";
import { AnimatePresence, MotionConfig, motion } from "motion/react";
import type { ReactNode } from "react";

const seconds = (value: string) => Number.parseFloat(value) / 1000;
const base = { duration: seconds(tokens["motion-base"]), ease: [0.2, 0, 0, 1] as const };
const fast = { duration: seconds(tokens["motion-fast"]), ease: "easeIn" as const };

/**
 * Keeps an overlay on screen while it animates out. `reducedMotion="user"`: when the system
 * asks for less motion, Motion drops movement and scale and keeps only the fade.
 */
export function Presence({ open, children }: { open: boolean; children: ReactNode }) {
  return (
    <MotionConfig reducedMotion="user">
      <AnimatePresence>{open ? children : null}</AnimatePresence>
    </MotionConfig>
  );
}

/** Backdrop: fades in and out. Pass as Base UI's `render`. */
export const fadeIn = (
  <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1, transition: base }} exit={{ opacity: 0, transition: fast }} />
);

/** Dialog panel: rises a little and grows into place. Pass as Base UI's `render`. */
export const popIn = (
  <motion.div
    initial={{ opacity: 0, y: 8, scale: 0.98 }}
    animate={{ opacity: 1, y: 0, scale: 1, transition: base }}
    exit={{ opacity: 0, y: 4, scale: 0.98, transition: fast }}
  />
);
