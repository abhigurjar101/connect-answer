import { Redirect, Tabs } from "expo-router";

import { useSession } from "../../src/SessionContext";
import { theme } from "../../src/theme";

/** Signed-in screens. The API checks the session on every call regardless. */
export default function SignedInLayout() {
  const { status } = useSession();
  if (status !== "signed_in") return <Redirect href="/" />;
  return (
    <Tabs screenOptions={{ tabBarActiveTintColor: theme.color.accent }}>
      <Tabs.Screen name="home" options={{ title: "Home" }} />
      <Tabs.Screen name="profile" options={{ title: "Profile" }} />
    </Tabs>
  );
}
