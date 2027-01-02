package com.hireline.app.pipeline;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;

import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.simple.JdbcClient;

import com.hireline.HireLineIntegrationTest;
import com.hireline.app.goal.CreateGoal;
import com.hireline.app.goal.ReviewRoleProfile;
import com.hireline.core.candidate.Actor;
import com.hireline.core.candidate.Stage;
import com.hireline.core.candidate.StageEvent;
import com.hireline.core.goal.AiDraftStatus;
import com.hireline.core.pipeline.Funnel;
import com.hireline.core.port.CandidateRepository;
import com.hireline.core.port.GoalRepository;
import com.hireline.core.port.StageEventRepository;

import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;

/** The forecast reads the whole goal's stage history at once, and reads it the same way as one person's history. */
@HireLineIntegrationTest
class ForecastQueriesTest {

    @Autowired CreateGoal createGoal;
    @Autowired ReviewRoleProfile review;
    @Autowired GoalRepository goals;
    @Autowired CandidateRepository candidates;
    @Autowired StageEventRepository events;
    @Autowired PipelineForecast pipeline;
    @Autowired JdbcClient jdbc;

    @Test
    void theForecastRunsTheSameNumberOfQueriesFor3CandidatesAndFor30() {
        long goal = approvedGoal();
        screened(goal, 3);
        List<String> forThree = queriesOfAForecast(goal, 3);

        screened(goal, 27);
        List<String> forThirty = queriesOfAForecast(goal, 30);

        assertThat(forThree).isNotEmpty(); // the count really sees the queries
        assertThat(forThirty).hasSameSizeAs(forThree);
    }

    @Test
    void eachPersonKeepsTheirOwnMovesOldestFirst() {
        long goal = approvedGoal();
        long noHistory = candidate(goal);
        long screened = candidate(goal);
        move(screened, null, Stage.APPLIED);
        move(screened, Stage.APPLIED, Stage.SCREENED);
        // Rejected from Applied, undone, then rejected from Screened: only the latest rejection counts. The rows
        // are saved newest first, so the order has to come from created_at.
        long rejectedTwice = candidate(goal);
        move(rejectedTwice, Stage.SCREENED, Stage.REJECTED);
        move(rejectedTwice, Stage.APPLIED, Stage.SCREENED);
        move(rejectedTwice, Stage.REJECTED, Stage.APPLIED);
        move(rejectedTwice, Stage.APPLIED, Stage.REJECTED);
        jdbc.sql("UPDATE stage_event SET created_at = now() - id * interval '1 second' WHERE candidate_id = :id")
                .param("id", rejectedTwice).update();
        candidates.moveStage(screened, Stage.APPLIED, Stage.SCREENED);
        candidates.moveStage(rejectedTwice, Stage.APPLIED, Stage.REJECTED);
        // Someone on another goal is not counted here.
        screened(approvedGoal(), 1);

        Funnel.Forecast forecast = pipeline.forecast(goal).orElseThrow().forecast();

        assertThat(forecast.row(Stage.APPLIED).count()).isEqualTo(1); // noHistory
        assertThat(forecast.row(Stage.SCREENED).count()).isEqualTo(1);
        assertThat(forecast.steps().get(0)).satisfies(step -> {
            assertThat(step.from()).isEqualTo(Stage.APPLIED);
            assertThat(step.passed()).isEqualTo(2);
            assertThat(step.failed()).isZero();
        });
        assertThat(forecast.steps().get(1)).satisfies(step -> {
            assertThat(step.from()).isEqualTo(Stage.SCREENED);
            assertThat(step.passed()).isZero();
            assertThat(step.failed()).isEqualTo(1);
        });
        assertThat(forecast.reached(Stage.APPLIED)).isEqualTo(3);
        assertThat(forecast.reached(Stage.SCREENED)).isEqualTo(2);
        assertThat(candidates.find(noHistory).orElseThrow().stage()).isEqualTo(Stage.APPLIED);
    }

    /** The SQL this thread ran for one forecast, which must have seen everyone. */
    private List<String> queriesOfAForecast(long goal, int people) {
        Logger jdbcLog = (Logger) LoggerFactory.getLogger(JdbcTemplate.class);
        Level before = jdbcLog.getLevel();
        ListAppender<ILoggingEvent> log = new ListAppender<>();
        log.start();
        jdbcLog.addAppender(log);
        jdbcLog.setLevel(Level.DEBUG);
        try {
            Funnel.Forecast forecast = pipeline.forecast(goal).orElseThrow().forecast();
            assertThat(forecast.steps().getFirst().passed()).isEqualTo(people);
        } finally {
            jdbcLog.setLevel(before);
            jdbcLog.detachAppender(log);
        }
        String me = Thread.currentThread().getName();
        return new ArrayList<>(log.list).stream()
                .filter(e -> e.getThreadName().equals(me))
                .map(ILoggingEvent::getFormattedMessage)
                .filter(m -> m.startsWith("Executing prepared SQL statement ["))
                .toList();
    }

    private void screened(long goal, int people) {
        for (int i = 0; i < people; i++) {
            long id = candidate(goal);
            move(id, null, Stage.APPLIED);
            move(id, Stage.APPLIED, Stage.SCREENED);
            candidates.moveStage(id, Stage.APPLIED, Stage.SCREENED);
        }
    }

    private long candidate(long goal) {
        return candidates.create(goal, "Forecast Candidate", null, "f", "text").id();
    }

    private void move(long candidate, Stage from, Stage to) {
        events.record(new StageEvent(candidate, from, to, Actor.RECRUITER, "Forecast test", null, false, null,
                StageEvent.Source.MANUAL));
    }

    private long approvedGoal() {
        long id = createGoal.create("Hire 20 SDRs, forecast queries test " + System.nanoTime()).id();
        await().atMost(Duration.ofSeconds(10)).until(() -> goals.find(id).orElseThrow().aiDraftStatus() == AiDraftStatus.DONE);
        review.approve(id, "Alex Recruiter");
        return id;
    }
}
