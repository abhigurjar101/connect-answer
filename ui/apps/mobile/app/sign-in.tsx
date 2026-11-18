import { router } from "expo-router";
import { useState } from "react";
import { Pressable, Text, TextInput, View } from "react-native";

import { signIn } from "../src/session";
import { useApi, useSession } from "../src/SessionContext";
import { theme } from "../src/theme";

const input = {
  minHeight: theme.control,
  borderWidth: 1,
  borderColor: theme.color.rule,
  borderRadius: theme.radius,
  backgroundColor: theme.color.surface,
  paddingHorizontal: theme.space[3],
  color: theme.color.text,
} as const;

/** Sign-in, checked with the same Zod schema as main-web (`@connect/forms/schemas`). */
export default function SignIn() {
  const api = useApi();
  const { establish } = useSession();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<{ email?: string; password?: string }>({});
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    setBusy(true);
    setMessage("");
    const result = await signIn(api, { email, password });
    setBusy(false);
    if (result.ok) {
      establish(result.session);
      router.replace("/home");
      return;
    }
    setErrors(result.fieldErrors);
    setMessage(result.message ?? "");
  };

  return (
    <View style={{ flex: 1, padding: theme.space[5], gap: theme.space[4] }}>
      <Text style={{ fontSize: 24, fontWeight: "600", color: theme.color.text }}>
        Sign in to Connect Answer
      </Text>
      {message ? (
        <Text accessibilityRole="alert" style={{ color: theme.color.danger }}>
          {message}
        </Text>
      ) : null}
      <View style={{ gap: theme.space[2] }}>
        <Text style={{ color: theme.color.text }}>Business email</Text>
        <TextInput
          accessibilityLabel="Business email"
          autoCapitalize="none"
          autoComplete="email"
          keyboardType="email-address"
          value={email}
          onChangeText={(value) => {
            setEmail(value);
            setErrors((current) => ({ ...current, email: undefined }));
          }}
          style={input}
        />
        {errors.email ? <Text style={{ color: theme.color.danger }}>{errors.email}</Text> : null}
      </View>
      <View style={{ gap: theme.space[2] }}>
        <Text style={{ color: theme.color.text }}>Password</Text>
        <TextInput
          accessibilityLabel="Password"
          secureTextEntry
          autoComplete="current-password"
          value={password}
          onChangeText={(value) => {
            setPassword(value);
            setErrors((current) => ({ ...current, password: undefined }));
          }}
          style={input}
        />
        {errors.password ? <Text style={{ color: theme.color.danger }}>{errors.password}</Text> : null}
      </View>
      <Pressable
        accessibilityRole="button"
        disabled={busy}
        onPress={() => void submit()}
        style={{
          minHeight: theme.control,
          borderRadius: theme.radius,
          backgroundColor: theme.color.accent,
          alignItems: "center",
          justifyContent: "center",
          opacity: busy ? 0.6 : 1,
        }}
      >
        <Text style={{ color: theme.color.accentInk, fontWeight: "600" }}>
          {busy ? "Signing in..." : "Sign in"}
        </Text>
      </Pressable>
    </View>
  );
}
