FROM node:20-alpine AS build
WORKDIR /workspace
ARG VITE_PMTILES_URL=/maps/sofia.pmtiles
ENV VITE_PMTILES_URL=${VITE_PMTILES_URL}
COPY . .
RUN npm ci
RUN npm run build --workspace @kibichi/ui
RUN npm run build --workspace @kibichi/console

FROM alpine:3.21
COPY --from=build /workspace/apps/console/dist /dist
CMD ["sh", "-c", "mkdir -p /public && cp -a /dist/. /public/"]
