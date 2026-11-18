import { FlatList, Text, View } from "react-native";

import { summarize } from "../../src/summary";
import { useSession } from "../../src/SessionContext";
import { theme } from "../../src/theme";

/** Home: the organizations the person can open, with their status. */
export default function Home() {
  const { session } = useSession();
  const summary = summarize(session);

  return (
    <View style={{ flex: 1, padding: theme.space[4], gap: theme.space[3] }}>
      <Text style={{ fontSize: 22, fontWeight: "600", color: theme.color.text }}>{summary.greeting}</Text>
      <Text style={{ color: theme.color.subtle }}>{summary.line}</Text>
      <FlatList
        data={session?.tenants ?? []}
        keyExtractor={(tenant) => tenant.id}
        contentContainerStyle={{ gap: theme.space[2] }}
        renderItem={({ item }) => (
          <View
            style={{
              backgroundColor: theme.color.surface,
              borderRadius: theme.radius,
              borderWidth: 1,
              borderColor: theme.color.rule,
              padding: theme.space[3],
            }}
          >
            <Text style={{ fontWeight: "600", color: theme.color.text }}>{item.name}</Text>
            <Text style={{ color: theme.color.subtle }}>
              {item.role} · {item.lifecycle_status}
            </Text>
          </View>
        )}
      />
    </View>
  );
}
