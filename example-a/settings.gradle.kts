rootProject.name = "example-a"

pluginManagement {
    repositories {
        gradlePluginPortal()
        mavenCentral()
    }
}

// Released artifacts only: everything comes from Maven Central.
dependencyResolutionManagement {
    repositories {
        mavenCentral()
    }
}
