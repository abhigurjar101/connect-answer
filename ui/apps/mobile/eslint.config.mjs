import config from "@connect/config/eslint.config.js";

export default [...config, { ignores: [".expo", "android", "ios", "expo-env.d.ts"] }];
