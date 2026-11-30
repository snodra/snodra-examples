package com.damoreira.snodra.examples.a

import org.springframework.boot.autoconfigure.SpringBootApplication
import org.springframework.boot.context.properties.ConfigurationPropertiesScan
import org.springframework.boot.runApplication
import org.springframework.context.ApplicationContextInitializer
import org.springframework.context.ConfigurableApplicationContext
import kotlin.system.exitProcess

/** example-a: the Kotlin example service of the Snodra examples (README.md, "What it owns"). */
@SpringBootApplication
@ConfigurationPropertiesScan
class ExampleAApplication

fun main(args: Array<String>) {
    // The schedule's settings before Spring: a wrong value stops the service with one line, `<VARIABLE>: <what is wrong>`.
    val schedule = try {
        ScheduleSettings.from(System::getenv)
    } catch (e: IllegalArgumentException) {
        System.err.println(e.message)
        exitProcess(2)
    }
    runApplication<ExampleAApplication>(*args) {
        addInitializers(ApplicationContextInitializer<ConfigurableApplicationContext> {
            it.beanFactory.registerSingleton("scheduleSettings", schedule)
        })
    }
}
