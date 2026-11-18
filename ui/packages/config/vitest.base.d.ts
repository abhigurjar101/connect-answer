export declare function vitestBase(options?: { dom?: boolean }): {
  test: {
    globals: boolean;
    environment: "jsdom" | "node";
    include: string[];
    css: boolean;
  };
};
