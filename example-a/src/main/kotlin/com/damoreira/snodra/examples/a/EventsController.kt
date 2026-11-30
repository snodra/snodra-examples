package com.damoreira.snodra.examples.a

import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.RequestParam
import org.springframework.web.bind.annotation.RestController

/** `GET /events/seen?type=&contains=`: the toy and story events this instance's `default` processor handled ([EventsSeen]). */
@RestController
class EventsController(private val events: EventsSeen) {
    @GetMapping("/events/seen")
    fun seen(@RequestParam(required = false) type: String?, @RequestParam(required = false) contains: String?): List<SeenEvent> =
        events.seen(type?.ifEmpty { null }, contains?.ifEmpty { null })
}
