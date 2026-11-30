import org.jetbrains.kotlin.gradle.dsl.JvmTarget

// example-a, the Kotlin example service: a Spring Boot application on the released Snodra library for Kotlin, with
// Kafka as its event store and MongoDB as its message store.
plugins {
    kotlin("jvm") version "2.4.21"
    kotlin("plugin.spring") version "2.4.21"
    id("org.springframework.boot") version "4.1.2"
    id("io.spring.dependency-management") version "1.1.7"
}

// The Boot BOM would otherwise downgrade the Kotlin compiler classpath below the plugin's version.
extra["kotlin.version"] = "2.4.21"

/** The Snodra library and its add-ons, one version for all. */
val snodraVersion = "0.10.1"

kotlin {
    jvmToolchain(25)
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_25)
        freeCompilerArgs.addAll("-Xjsr305=strict")
    }
}

dependencies {
    implementation("com.damoreira.snodra:snodra-messaging:$snodraVersion")
    // The event store: the service's events on Kafka (and the partner's reply topic as an external source).
    implementation("com.damoreira.snodra:snodra-messaging-kafka:$snodraVersion")
    // The message store: the outbox, the processed events, the dead letters and the saga in the service's MongoDB.
    implementation("com.damoreira.snodra:snodra-messaging-mongo:$snodraVersion")
    implementation("org.springframework.boot:spring-boot-starter-webmvc")
    implementation("org.springframework.boot:spring-boot-starter-actuator")
    // Metrics over OTLP/HTTP when SNODRA_OTLP_METRICS_ENABLED is set (application.yaml).
    implementation("io.micrometer:micrometer-registry-otlp")
    implementation("org.springframework.boot:spring-boot-opentelemetry")
    implementation("tools.jackson.module:jackson-module-kotlin")
    implementation("org.jetbrains.kotlin:kotlin-reflect")
    // Spring MVC runs `suspend fun` controller methods through Reactor.
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-reactor")

    testImplementation("com.damoreira.snodra:snodra-messaging-test:$snodraVersion")
    testImplementation("org.springframework.boot:spring-boot-starter-test")
    testImplementation("org.jetbrains.kotlin:kotlin-test-junit5")
    testRuntimeOnly("org.junit.platform:junit-platform-launcher")
}

// The shared schemas of contracts/schemas/, copied byte for byte as the library's override resources:
// `<type>.json` becomes `snodra/schemas/<type>.v1.schema.json`, `<type>.response.json`
// `snodra/schemas/<type>.Response.v1.schema.json` (contracts/messages.md, "Which types have schema files").
val contractSchemas = layout.projectDirectory.dir("../contracts/schemas")

tasks.processResources {
    from(contractSchemas) {
        include("*.json")
        into("snodra/schemas")
        rename { name ->
            if (name.endsWith(".response.json")) name.removeSuffix(".response.json") + ".Response.v1.schema.json"
            else name.removeSuffix(".json") + ".v1.schema.json"
        }
    }
}

tasks.withType<Test>().configureEach {
    useJUnitPlatform()
    // SchemaOverridesTest compares the copies with the checked-in files.
    systemProperty("contracts.schemas", contractSchemas.asFile.absolutePath)
}

// One runnable jar, under a fixed name for the Dockerfile.
tasks.named<Jar>("jar") { enabled = false }
tasks.named<org.springframework.boot.gradle.tasks.bundling.BootJar>("bootJar") {
    archiveFileName.set("example-a.jar")
}
