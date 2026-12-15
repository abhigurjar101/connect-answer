import type { Meta, StoryObj } from "@storybook/react-vite";

import { Button } from "./Button";

const meta = { title: "Kit/Button", component: Button, args: { children: "Save" } } satisfies Meta<typeof Button>;
export default meta;
type Story = StoryObj<typeof meta>;

export const Primary: Story = {};
export const Secondary: Story = { args: { tone: "secondary", children: "Cancel" } };
export const Danger: Story = { args: { tone: "danger", children: "Delete" } };
export const Pending: Story = { args: { pending: true, children: "Saving" } };
export const Disabled: Story = { args: { disabled: true } };
