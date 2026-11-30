package com.damoreira.snodra.examples.partner

import org.springframework.http.HttpStatus
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.PathVariable
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RequestBody
import org.springframework.web.bind.annotation.RequestHeader
import org.springframework.web.bind.annotation.RestController
import org.springframework.web.server.ResponseStatusException

/**
 * The partner's HTTP API (`contracts/partner.md`):
 * `curl -X POST localhost:8095/jobs -H 'Idempotency-Key: k1' -H 'content-type: application/json' -d '{"jobId":"j1","name":"poll-ada"}'`.
 */
@RestController
class PartnerController(private val partner: FakePartner) {
    @PostMapping("/jobs")
    fun submit(@RequestHeader("Idempotency-Key") key: String, @RequestBody job: JobRequest): SubmitResult = try {
        partner.submit(key, job)
    } catch (e: IllegalArgumentException) {
        throw ResponseStatusException(HttpStatus.BAD_REQUEST, e.message)
    }

    @GetMapping("/jobs/{jobId}")
    fun status(@PathVariable jobId: String): JobStatus =
        partner.status(jobId) ?: throw ResponseStatusException(HttpStatus.NOT_FOUND, "no job $jobId")
}
