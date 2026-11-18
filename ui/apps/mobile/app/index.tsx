import { Redirect } from "expo-router";
import { useEffect } from "react";
import { ActivityIndicator, Pressable, Text, View } from "react-native";

import { useSession } from "../src/SessionContext";
import { theme } from "../src/theme";

/** Decides where to start: home when signed in, otherwise sign-in. */
export default function Start() {
  const { status, load } = useSession();

  useEffect(() => {
    load();
  }, [load]);

  if (status === "signed_in") return <Redirect href="/home" />;
  if (status === "signed_out") return <Redirect href="/sign-in" />;
  if (status === "unreachable") {
    return (
      <View style={{ flex: 1, justifyContent: "center", padding: theme.space[5], gap: theme.space[3] }}>
        <Text style={{ fontSize: 20, fontWeight: "600", color: theme.color.text }}>
          We couldn&apos;t reach Connect Answer
        </Text>
        <Text style={{ color: theme.color.subtle }}>Check your connection, then try again.</Text>
        <Pressable accessibilityRole="button" onPress={load}>
          <Text style={{ color: theme.color.accent, fontWeight: "600" }}>Try again</Text>
        </Pressable>
      </View>
    );
  }
  return (
    <View style={{ flex: 1, justifyContent: "center", alignItems: "center" }}>
      <ActivityIndicator color={theme.color.accent} accessibilityLabel="Loading your workspace" />
    </View>
  );
}
