# HireLine as an image a server can run. How to run it: README, "Run the image".
FROM maven:3.9-eclipse-temurin-21 AS build
WORKDIR /build
COPY pom.xml .
COPY src/main src/main
RUN mvn -B -ntp -DskipTests package

FROM eclipse-temurin:21-jre
# The number is fixed, so a folder on the server can be given to this user.
RUN useradd --system --uid 10001 --no-create-home hireline \
    && mkdir -p /data/uploads && chown hireline /data/uploads
WORKDIR /app
COPY --from=build /build/target/hireline-*.jar hireline.jar
# Uploaded resumes. Mount a volume here, or they go when the container does.
ENV UPLOADS_DIR=/data/uploads
USER 10001
EXPOSE 8080
ENTRYPOINT ["java", "-jar", "hireline.jar"]
