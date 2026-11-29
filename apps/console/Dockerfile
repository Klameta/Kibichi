FROM node:20-alpine AS build
WORKDIR /workspace
ARG VITE_PMTILES_URL=/tiles/sofia.pmtiles
ARG VITE_BASE_PATH=./
ARG VITE_API_BASE_URL=/api/
ARG VITE_DEMO_AUTH_ENABLED=false
ARG PUBLIC_BASE_URL=
ENV VITE_PMTILES_URL=${VITE_PMTILES_URL}
ENV VITE_BASE_PATH=${VITE_BASE_PATH}
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}
ENV VITE_DEMO_AUTH_ENABLED=${VITE_DEMO_AUTH_ENABLED}
ENV PUBLIC_BASE_URL=${PUBLIC_BASE_URL}
COPY . .
RUN npm ci
RUN npm run build --workspace @kibichi/ui
RUN npm run build --workspace @kibichi/api-client
RUN npm run build --workspace @kibichi/i18n
RUN npm run build --workspace @kibichi/console
RUN npm run web --workspace @kibichi/mobile

FROM alpine:3.21
COPY --from=build /workspace/apps/console/dist /dist/console
COPY --from=build /workspace/apps/mobile/dist-web /dist/m
CMD ["sh", "-c", "mkdir -p /public/m && cp -a /dist/console/. /public/ && cp -a /dist/m/. /public/m/"]
