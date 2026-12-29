# Build stage
FROM node:22.24-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY ./ .
RUN npm run build

# Serve stage
FROM nginx:1.30-alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY docker/entrypoint.sh /docker-entrypoint.sh
RUN chmod +x /docker-entrypoint.sh
EXPOSE 80
ENTRYPOINT ["/docker-entrypoint.sh"]
