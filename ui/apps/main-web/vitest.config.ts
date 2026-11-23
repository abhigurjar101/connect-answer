import { vitestBase } from "@connect/config/vitest.base.js";
import { defineConfig } from "vitest/config";

export default defineConfig(vitestBase({ dom: true }));
