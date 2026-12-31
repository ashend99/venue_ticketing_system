# The website (staff dashboard and buyer site): built with Node, served by nginx.
# Build context is this folder: docker build frontend

FROM node:22-slim AS build
WORKDIR /app
# Dependencies first, so this layer is cached until the lock file changes.
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.28-alpine
# nginx fills ${PORT} into the template when the container starts.
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html
ENV PORT=8000
EXPOSE 8000
