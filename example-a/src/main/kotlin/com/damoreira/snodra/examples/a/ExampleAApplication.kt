package com.damoreira.snodra.examples.a

import org.springframework.boot.autoconfigure.SpringBootApplication
import org.springframework.boot.context.properties.ConfigurationPropertiesScan
import org.springframework.boot.runApplication

/** example-a: the Kotlin example service of the Snodra examples (README.md, "What it owns"). */
@SpringBootApplication
@ConfigurationPropertiesScan
class ExampleAApplication

fun main(args: Array<String>) {
    runApplication<ExampleAApplication>(*args)
}
