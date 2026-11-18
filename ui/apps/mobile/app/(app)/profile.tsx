import { router } from "expo-router";
import { Pressable, Text, View } from "react-native";

import { useSession } from "../../src/SessionContext";
import { theme } from "../../src/theme";

/** Profile: who is signed in, and the way out. */
export default function Profile() {
  const { session, signOut } = useSession();

  const leave = async () => {
    try {
      await signOut();
    } finally {
      router.replace("/sign-in");
    }
  };

  return (
    <View style={{ flex: 1, padding: theme.space[4], gap: theme.space[3] }}>
      <Text style={{ fontSize: 22, fontWeight: "600", color: theme.color.text }}>
        {session?.user.full_name ?? ""}
      </Text>
      <Text style={{ color: theme.color.subtle }}>{session?.user.email ?? ""}</Text>
      <Pressable accessibilityRole="button" onPress={() => void leave()}>
        <Text style={{ color: theme.color.accent, fontWeight: "600" }}>Sign out</Text>
      </Pressable>
    </View>
  );
}
