package com.hireline.app.work;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.stream.Collectors;
import java.util.stream.IntStream;

import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.boot.autoconfigure.EnableAutoConfiguration;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.ComponentScan;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.FilterType;
import org.springframework.context.annotation.Primary;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;
import org.testcontainers.containers.PostgreSQLContainer;

import com.hireline.HireLineApplication;
import com.hireline.adapter.llm.FakeLlmClient;
import com.hireline.app.agent.AskAgent;
import com.hireline.app.candidate.DraftRejectionFeedback;
import com.hireline.app.candidate.MoveStage;
import com.hireline.app.candidate.ScreenCandidate;
import com.hireline.app.email.QueueEmail;
import com.hireline.app.goal.CreateGoal;
import com.hireline.app.goal.ReviewRoleProfile;
import com.hireline.app.interview.InterviewSession;
import com.hireline.app.interview.InviteToInterview;
import com.hireline.app.interview.ScoreInterview;
import com.hireline.app.interviewer.SummarizeRound;
import com.hireline.app.manager.SendManagerMessage;
import com.hireline.app.qa.AskAboutTheJob;
import com.hireline.core.candidate.Candidate;
import com.hireline.core.candidate.CandidateSource;
import com.hireline.core.candidate.Stage;
import com.hireline.core.email.EmailKind;
import com.hireline.core.email.OutgoingEmail;
import com.hireline.core.goal.AiDraftStatus;
import com.hireline.core.interview.EndedBy;
import com.hireline.core.interview.Interview;
import com.hireline.core.interview.TranscriptTurn;
import com.hireline.core.port.CandidateRepository;
import com.hireline.core.port.EmailSender;
import com.hireline.core.port.GoalRepository;
import com.hireline.core.port.InterviewRepository;
import com.hireline.core.port.LlmClient;
import com.hireline.core.port.LlmRequest;
import com.hireline.core.port.LlmResponse;

/**
 * Whole copies of the app on one database, as when a new version takes over from the old one. Each copy has an AI of its
 * own that can be held, so a copy can be stopped in the middle of its work.
 */
class TwoCopiesTest {

    private static final PostgreSQLContainer<?> POSTGRES = new PostgreSQLContainer<>("postgres:16");
    private static final Duration SOON = Duration.ofSeconds(20);

    private final List<Copy> copies = new ArrayList<>();
    private final List<OutgoingEmail> sent = new CopyOnWriteArrayList<>();
    private String database;

    @BeforeAll
    static void startPostgres() {
        POSTGRES.start();
    }

    @AfterAll
    static void stopPostgres() {
        POSTGRES.stop();
    }

    @BeforeEach
    void makeDatabase() {
        database = "copies_" + UUID.randomUUID().toString().replace("-", "");
        server("hireline_admin").sql("CREATE DATABASE " + database).update();
    }

    @AfterEach
    void stopCopies() {
        copies.forEach(copy -> copy.ai.free());
        copies.forEach(Copy::stop);
    }

    @Test
    void theNewCopyLeavesTheOldOnesWorkAloneAndThenFinishesOnlyWhatItDropped() throws Exception {
        Copy old = start("old", "hireline.work.finish-in=200ms");
        long oldGoal = old.approvedGoal();
        old.ai.hold();
        old.startOneOfEach(oldGoal);
        Map<String, String> before = unfinished();
        assertThat(before).as("one of each kind").hasSize(BackgroundWork.Kind.values().length);

        Copy fresh = start("new");
        Thread.sleep(1500); // it looks every 100 ms
        assertThat(unfinished()).isEqualTo(before);
        assertThat(fresh.ai.asked).isEmpty();

        long newGoal = fresh.approvedGoal();
        fresh.ai.asked.clear();
        fresh.ai.hold();
        fresh.startOneOfEach(newGoal);
        Map<String, String> own = unfinished();
        own.keySet().removeAll(before.keySet());
        assertThat(own).hasSize(BackgroundWork.Kind.values().length);

        old.stop();
        // Dropped work of these kinds is marked as failed, and the rest waits for a free thread.
        List<String> failed = List.of("agent_run", "manager_turn", "rejection_feedback_draft");
        await().atMost(SOON).until(() -> unfinished().keySet().stream()
                .noneMatch(row -> before.containsKey(row) && failed.contains(row.split(" ")[0])));
        Thread.sleep(500);
        assertThat(unfinished()).as("its own work").containsAllEntriesOf(own);

        fresh.ai.free();
        await().atMost(SOON).untilAsserted(() -> assertThat(unfinished()).isEmpty());
        assertThat(fresh.ai.asked).as("nothing is asked twice").doesNotHaveDuplicates();
        before.keySet().forEach(row -> assertThat(status(row)).as(row)
                .isEqualTo(failed.contains(row.split(" ")[0]) ? "FAILED" : doneStatus(row)));
        own.keySet().forEach(row -> assertThat(status(row)).as(row).isEqualTo(doneStatus(row)));

        // The old copy's AI answers after all. Too late: nothing changes.
        Map<String, String> after = statuses();
        old.ai.free();
        Thread.sleep(500);
        assertThat(statuses()).isEqualTo(after);
    }

    @Test
    void workThatTheOldCopyFinishesWhileItStopsIsNotDoneAgain() throws Exception {
        Copy old = start("old", "hireline.work.finish-in=20s");
        long goal = old.approvedGoal();
        old.ai.hold();
        long candidate = old.candidate(goal);
        old.bean(ScreenCandidate.class).screenInBackground(candidate);
        old.ai.awaitAsked("extract-resume-facts");
        Copy fresh = start("new");

        CompletableFuture<Void> stopped = CompletableFuture.runAsync(old::stop);
        Thread.sleep(1000);
        assertThat(stopped).isNotDone();
        assertThat(unfinished()).containsOnlyKeys("candidate " + candidate);
        old.ai.free();
        stopped.get(20, TimeUnit.SECONDS);

        assertThat(status("candidate " + candidate)).isEqualTo("DONE");
        Thread.sleep(500);
        assertThat(fresh.ai.asked).isEmpty();
    }

    @Test
    void aRestartOrACrashIsPickedUpAtTheNextStart() {
        Copy old = start("old", "hireline.work.finish-in=0s");
        long goal = old.approvedGoal();
        old.ai.hold();
        old.startOneOfEach(goal);
        Map<String, String> before = unfinished();
        old.stop();
        assertThat(unfinished()).as("as a crash leaves it").isEqualTo(before);

        Copy next = start("next", "hireline.work.look-every=1h"); // so it is the start that does it
        await().atMost(SOON).untilAsserted(() -> assertThat(unfinished()).isEmpty());
        assertThat(next.ai.asked).doesNotHaveDuplicates();
        before.keySet().forEach(row -> assertThat(status(row)).as(row).isIn("FAILED", doneStatus(row)));
        assertThat(before.keySet().stream().filter(row -> status(row).equals("FAILED")).map(row -> row.split(" ")[0]))
                .containsExactlyInAnyOrder("agent_run", "manager_turn", "rejection_feedback_draft");
    }

    /** The request starts AI work after the stop began, and that work waits for the next copy. */
    @Test
    void aRequestThatIsRunningWhenTheCopyIsToldToStopGetsItsAnswer() throws Exception {
        Copy old = start("old");
        old.ai.hold();
        CompletableFuture<HttpResponse<String>> answer = HttpClient.newHttpClient().sendAsync(
                HttpRequest.newBuilder(old.address("/test/slow-goal")).POST(HttpRequest.BodyPublishers.noBody()).build(),
                HttpResponse.BodyHandlers.ofString());
        assertThat(old.slow.reached.await(10, TimeUnit.SECONDS)).isTrue();

        CompletableFuture<Void> stopped = CompletableFuture.runAsync(old::stop);
        await().atMost(SOON).until(() -> refusesNewRequests(old));
        assertThat(answer).isNotDone();
        old.slow.goOn.countDown();

        assertThat(answer.get(20, TimeUnit.SECONDS).statusCode()).isEqualTo(200);
        String goal = "hiring_goal " + answer.get().body();
        old.ai.free();
        stopped.get(40, TimeUnit.SECONDS);
        start("new");
        await().atMost(SOON).untilAsserted(() -> assertThat(status(goal)).isEqualTo("DONE"));
    }

    @Test
    void eachEmailGoesOutOnceWhileOneCopyTakesOver() {
        Copy old = start("old", "hireline.mail.send-every=50ms");
        long candidate = old.candidate(old.approvedGoal());
        start("new", "hireline.mail.send-every=50ms");
        List<String> addresses = IntStream.range(0, 80).mapToObj(i -> "once" + i + "@example.com").toList();
        addresses.forEach(to -> old.bean(QueueEmail.class).queue(candidate, to, EmailKind.THANK_YOU, null,
                Map.of("name", "Asha", "role", "SDR", "deleteLink", "http://localhost/privacy/x"), Duration.ZERO));
        await().atMost(SOON).until(() -> sent.size() > 10);
        old.stop();

        await().atMost(SOON).until(() -> sent.size() >= addresses.size());
        assertThat(sent).extracting(OutgoingEmail::to).containsExactlyInAnyOrderElementsOf(addresses);
    }

    // --- the copies ---

    private Copy start(String name, String... settings) {
        Copy copy = new Copy(settings);
        copies.add(copy);
        return copy;
    }

    private final class Copy {

        private final HeldAi ai = new HeldAi();
        private final SlowGoal slow = new SlowGoal();
        private final ConfigurableApplicationContext app;

        Copy(String... settings) {
            List<String> all = new ArrayList<>(List.of("server.port=0", "server.address=127.0.0.1",
                    "spring.datasource.url=" + url(database), "spring.datasource.username=" + POSTGRES.getUsername(),
                    "spring.datasource.password=" + POSTGRES.getPassword(), "hireline.llm.provider=fake",
                    "hireline.llm.fallback.provider=none", "hireline.uploads-dir=target/test-uploads",
                    "hireline.mail.redirect-to=", "spring.mail.host=localhost", "hireline.mail.send-every=1h",
                    "hireline.work.database-settles-in=0s", "hireline.work.look-every=100ms"));
            all.removeIf(one -> List.of(settings).stream().anyMatch(own -> own.split("=")[0].equals(one.split("=")[0])));
            all.addAll(List.of(settings));
            app = new SpringApplicationBuilder(WholeApp.class)
                    .initializers(context -> {
                        var beans = (org.springframework.context.support.GenericApplicationContext) context;
                        beans.registerBean("heldAi", HeldAi.class, () -> ai, bean -> bean.setPrimary(true));
                        beans.registerBean("slowGoal", SlowGoal.class, () -> slow);
                        beans.registerBean("recorder", EmailSender.class, () -> TwoCopiesTest.this::send,
                                bean -> bean.setPrimary(true));
                    })
                    .run(all.stream().map(setting -> "--" + setting).toArray(String[]::new));
            slow.createGoal = bean(CreateGoal.class);
        }

        void stop() {
            app.close();
        }

        <T> T bean(Class<T> type) {
            return app.getBean(type);
        }

        URI address(String path) {
            return URI.create("http://127.0.0.1:" + app.getEnvironment().getProperty("local.server.port") + path);
        }

        long approvedGoal() {
            long id = bean(CreateGoal.class).create("Hire 6 SDRs " + UUID.randomUUID()).id();
            await().atMost(SOON).until(() ->
                    bean(GoalRepository.class).find(id).orElseThrow().aiDraftStatus() == AiDraftStatus.DONE);
            bean(ReviewRoleProfile.class).approve(id, "Alex Recruiter");
            return id;
        }

        long candidate(long goal) {
            String unique = UUID.randomUUID().toString();
            return bean(CandidateRepository.class).create(goal, "Asha " + unique, unique + "@example.com", "f",
                    "Three years of SaaS sales. " + unique, CandidateSource.APPLIED).id();
        }

        /** One piece of work of every kind, each on a row of its own. More than there are threads, so some wait. */
        void startOneOfEach(long goal) {
            CandidateRepository candidates = bean(CandidateRepository.class);
            InterviewRepository interviews = bean(InterviewRepository.class);
            bean(CreateGoal.class).create("Hire 2 AEs " + UUID.randomUUID(), 3, true);
            bean(CreateGoal.class).create("Hire 3 AEs " + UUID.randomUUID());
            bean(ScreenCandidate.class).screenInBackground(candidate(goal));

            Interview talking = interviewOf(goal);
            bean(InterviewSession.class).send(talking.token(), "How do you track follow-ups today?");
            Interview over = interviewOf(goal);
            interviews.addCandidateMessage(over.id(), TranscriptTurn.candidate("A demo on Tuesday then?", Instant.now()));
            interviews.complete(over.id(), EndedBy.CANDIDATE);
            bean(ScoreInterview.class).scoreInBackground(over.id());

            bean(DraftRejectionFeedback.class).draftInBackground(interviewOf(goal).candidateId());
            long summary = jdbc().sql("""
                    INSERT INTO round_feedback (candidate_id, for_stage, verdict, transcript, summary_status)
                    VALUES (:candidate, 'ROUND_2', 'STRONG_HIRE', :transcript, 'SUMMARIZING') RETURNING id
                    """).param("candidate", read(goal)).param("transcript", "We talked. " + UUID.randomUUID())
                    .query(Long.class).single();
            bean(SummarizeRound.class).summarizeInBackground(summary);
            Candidate asking = candidates.find(read(goal)).orElseThrow();
            bean(AskAboutTheJob.class).ask(asking.accessToken(), "What is the salary for this role? " + UUID.randomUUID());
            bean(AskAgent.class).ask(goal);
            bean(SendManagerMessage.class).send(goal, "Who are the finalists?");
        }

        private Interview interviewOf(long goal) {
            long candidate = read(goal);
            bean(MoveStage.class).move(candidate, Stage.APPLIED, Stage.SCREENED, null, null);
            Interview interview = bean(InviteToInterview.class).invite(candidate);
            bean(InterviewSession.class).start(interview.token(), true);
            return interview;
        }

        /** A candidate whose resume needs no more reading. */
        private long read(long goal) {
            long candidate = candidate(goal);
            jdbc().sql("UPDATE candidate SET ai_facts_status = 'FAILED' WHERE id = :id").param("id", candidate).update();
            return candidate;
        }
    }

    private void send(OutgoingEmail email) {
        try {
            Thread.sleep(10); // a mail server takes a moment, so both copies are in the middle of it
        } catch (InterruptedException e) {
            throw new IllegalStateException(e);
        }
        sent.add(email);
    }

    private static boolean refusesNewRequests(Copy copy) {
        try (var socket = new java.net.Socket()) {
            socket.connect(new java.net.InetSocketAddress("127.0.0.1", copy.address("/").getPort()), 500);
            return false;
        } catch (java.io.IOException e) {
            return true;
        }
    }

    /** The fake AI, which can be told to keep everyone waiting. */
    static class HeldAi implements LlmClient {

        private final FakeLlmClient fake = new FakeLlmClient();
        private final List<LlmRequest> asked = new CopyOnWriteArrayList<>();
        private volatile CountDownLatch gate = new CountDownLatch(0);

        void hold() {
            gate = new CountDownLatch(1);
        }

        void free() {
            gate.countDown();
        }

        void awaitAsked(String prompt) {
            await().atMost(SOON).until(() -> asked.stream().anyMatch(request -> request.promptName().equals(prompt)));
        }

        @Override
        public String model() {
            return fake.model();
        }

        @Override
        public LlmResponse complete(LlmRequest request) {
            asked.add(request);
            try {
                gate.await();
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt(); // so a second try fails too
                throw new com.hireline.core.port.LlmException("interrupted");
            }
            return fake.complete(request);
        }
    }

    /** A slow request that ends by starting AI work. */
    @RestController
    static class SlowGoal {

        private final CountDownLatch reached = new CountDownLatch(1);
        private final CountDownLatch goOn = new CountDownLatch(1);
        private volatile CreateGoal createGoal;

        @PostMapping("/test/slow-goal")
        long create() throws InterruptedException {
            reached.countDown();
            goOn.await();
            return createGoal.create("Hire 4 SDRs, slowly").id();
        }
    }

    /** HireLineApplication without the settings that belong to other tests. */
    @Configuration
    @EnableAutoConfiguration
    @EnableScheduling
    @ComponentScan(basePackageClasses = HireLineApplication.class, excludeFilters = {
            @ComponentScan.Filter(type = FilterType.ASSIGNABLE_TYPE, classes = {HireLineApplication.class, SlowGoal.class}),
            @ComponentScan.Filter(type = FilterType.ANNOTATION, classes = TestConfiguration.class)})
    static class WholeApp {
    }

    // --- what the database says ---

    /** Each kind of work's table, the column that says how far it is, and what it says while the AI is busy. */
    private static final String STATUSES = """
            SELECT 'hiring_goal ' || id AS item, ai_draft_status AS status FROM hiring_goal
            UNION ALL SELECT 'candidate ' || id, ai_facts_status FROM candidate
            UNION ALL SELECT 'interview ' || id, coalesce(scoring_status, CASE WHEN awaiting_buyer THEN 'AWAITING' ELSE 'ANSWERED' END)
                FROM interview
            UNION ALL SELECT 'round_feedback ' || id, summary_status FROM round_feedback
            UNION ALL SELECT 'candidate_question ' || id, status FROM candidate_question
            UNION ALL SELECT 'rejection_feedback_draft ' || candidate_id, status FROM rejection_feedback_draft
            UNION ALL SELECT 'agent_run ' || id, status FROM agent_run
            UNION ALL SELECT 'manager_turn ' || id, status FROM manager_turn
            """;
    private static final List<String> BUSY = List.of("ASKING", "DRAFTING", "EXTRACTING", "SCORING", "AWAITING",
            "SUMMARIZING", "ANSWERING", "RUNNING");

    private Map<String, String> statuses() {
        Map<String, String> found = new TreeMap<>();
        jdbc().sql(STATUSES).query((row, n) -> found.put(row.getString("item"), row.getString("status"))).list();
        return found;
    }

    private Map<String, String> unfinished() {
        return statuses().entrySet().stream().filter(row -> BUSY.contains(row.getValue()))
                .collect(Collectors.toMap(Map.Entry::getKey, Map.Entry::getValue, (a, b) -> a, TreeMap::new));
    }

    private String status(String row) {
        return statuses().get(row);
    }

    /** What the fake AI's answer leads to. */
    private String doneStatus(String row) {
        return switch (row.split(" ")[0]) {
            case "hiring_goal" -> status(row).equals("QUESTIONS") ? "QUESTIONS" : "DONE";
            case "interview" -> status(row).equals("ANSWERED") ? "ANSWERED" : "DONE";
            case "candidate_question" -> status(row).equals("FOR_RECRUITER") ? "FOR_RECRUITER" : "ANSWERED";
            default -> "DONE";
        };
    }

    private JdbcClient jdbc() {
        return server(database);
    }

    private static JdbcClient server(String database) {
        return JdbcClient.create(new org.springframework.jdbc.datasource.DriverManagerDataSource(
                database.equals("hireline_admin") ? POSTGRES.getJdbcUrl() : url(database), POSTGRES.getUsername(),
                POSTGRES.getPassword()));
    }

    private static String url(String database) {
        return "jdbc:postgresql://" + POSTGRES.getHost() + ":" + POSTGRES.getMappedPort(5432) + "/" + database;
    }
}
