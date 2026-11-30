# syntax=docker/dockerfile:1
# example-a, the Kotlin example service. Context = the repository root, for the shared schemas in contracts/schemas/:
#   docker build -f example-a/Dockerfile -t snodra-examples-example-a:dev .
FROM eclipse-temurin:25-jdk AS build
WORKDIR /src
COPY contracts/schemas/ contracts/schemas/
COPY example-a/ example-a/
WORKDIR /src/example-a
# sharing=locked: compose may build several Gradle projects at once, and two Gradle runs on one cache collide on its
# journal lock.
RUN --mount=type=cache,target=/root/.gradle,sharing=locked ./gradlew bootJar --no-daemon -x test \
    && cp build/libs/example-a.jar /app.jar

FROM eclipse-temurin:25-jre
WORKDIR /app
COPY --from=build /app.jar /app/app.jar
ENV SERVER_PORT=8080
EXPOSE 8080
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
