module.exports = {
  testEnvironment: "node",
  testMatch: ["**/tests/workflow.test.js"],
  transform: {
    "^.+\\.[jt]sx?$": ["babel-jest", { presets: ["babel-preset-expo"] }],
  },
};
