FROM node:24-bookworm-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
COPY services/web/package.json services/web/package.json
COPY services/agent-runtime/package.json services/agent-runtime/package.json
RUN npm ci --ignore-scripts
COPY services/web services/web
RUN npm run build:web

FROM nginx:alpine
COPY services/web/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/services/web/dist /usr/share/nginx/html
