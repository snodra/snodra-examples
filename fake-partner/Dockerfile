# syntax=docker/dockerfile:1
# fake-partner, the sandbox's external partner. Context = the repository root:
#   docker build -f fake-partner/Dockerfile -t snodra-examples-fake-partner:dev .
FROM eclipse-temurin:25-jdk AS build
WORKDIR /src
COPY fake-partner/ .
# sharing=locked: compose may build several Gradle projects at once, and two Gradle runs on one cache collide on its
# journal lock.
RUN --mount=type=cache,target=/root/.gradle,sharing=locked ./gradlew bootJar --no-daemon -x test \
    && cp build/libs/fake-partner.jar /app.jar

FROM eclipse-temurin:25-jre
WORKDIR /app
COPY --from=build /app.jar /app/app.jar
ENV SERVER_PORT=8080
EXPOSE 8080
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
