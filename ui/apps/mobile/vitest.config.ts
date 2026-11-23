import { vitestBase } from "@connect/config/vitest.base.js";
import { defineConfig } from "vitest/config";

// Unit tests cover the platform-free modules in src/ (session, schemas, summary).
// Screens are React Native and are exercised on a device or simulator.
export default defineConfig(vitestBase());
