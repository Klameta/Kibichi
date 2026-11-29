module.exports = ({ config }) => ({
  ...config,
  experiments: {
    ...config.experiments,
    baseUrl: "/m",
  },
  extra: {
    ...config.extra,
    publicBaseUrl: process.env.PUBLIC_BASE_URL || "",
  },
});
