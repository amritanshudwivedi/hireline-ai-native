package com.hireline.app.work;

import java.time.Duration;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.locks.ReadWriteLock;
import java.util.concurrent.locks.ReentrantReadWriteLock;
import java.util.function.Supplier;
import java.util.stream.Collectors;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.web.context.WebServerGracefulShutdownLifecycle;
import org.springframework.context.SmartLifecycle;
import org.springframework.scheduling.concurrent.CustomizableThreadFactory;
import org.springframework.stereotype.Component;

/**
 * Slow AI work, in the background (design rule 5). It knows what this copy of the app has queued or running, so that
 * {@link PickUpDroppedWork} takes only what a copy that is gone left behind.
 *
 * <p>When the app stops, running work gets a little time to finish and queued work doesn't start. What is left stays
 * unfinished in the database, for the next copy.
 */
@Component
public class BackgroundWork implements SmartLifecycle {

    /** With an id, one piece of work. REJECTION_FEEDBACK goes by the candidate, the others by their own row. */
    public enum Kind {
        INTAKE_QUESTION, PROFILE_DRAFT, SCREENING, BUYER_REPLY, INTERVIEW_SCORING, ROUND_SUMMARY, CANDIDATE_QUESTION,
        REJECTION_FEEDBACK, AGENT_RUN, MANAGER_ANSWER
    }

    private record Item(Kind kind, long id) {
    }

    /** The jobs this copy has for one item. They run one after the other, each on what the last one saved. */
    private static final class Jobs {
        private int count; // changed only inside the map's compute
    }

    private static final Logger log = LoggerFactory.getLogger(BackgroundWork.class);
    private static final int THREADS = 8;

    private final ExecutorService threads = Executors.newFixedThreadPool(THREADS, new CustomizableThreadFactory("work-"));
    private final Map<Item, Jobs> mine = new ConcurrentHashMap<>();
    private final ReadWriteLock saving = new ReentrantReadWriteLock();
    private final Duration finishIn;
    private volatile boolean running;
    private volatile boolean stopping;

    BackgroundWork(@Value("${hireline.work.finish-in:25s}") Duration finishIn) {
        this.finishIn = finishIn;
    }

    /** Returns at once. The job must look at what is saved first: an earlier job may have done the work. */
    public void start(Kind kind, long id, Runnable job) {
        Item item = new Item(kind, id);
        Jobs jobs = mine.compute(item, (key, known) -> {
            Jobs all = known == null ? new Jobs() : known;
            all.count++;
            return all;
        });
        try {
            threads.execute(() -> run(item, jobs, job));
        } catch (RejectedExecutionException e) {
            log.info("{} {} is left for the next copy of the app: this one is stopping", kind, id);
            done(item);
        }
    }

    /**
     * Saves something new and starts the work on it, with no {@link #pickUp} in between: that would take the saved row
     * for dropped work. Needed where such work is marked as failed. Work that is only started again can do without,
     * because both jobs run one after the other and the second finds nothing left to do.
     */
    public <T> T saveAndStart(Supplier<T> action) {
        saving.readLock().lock();
        try {
            return action.get();
        } finally {
            saving.readLock().unlock();
        }
    }

    /** Runs the pick-up while no {@link #saveAndStart} is halfway. */
    void pickUp(Runnable action) {
        saving.writeLock().lock();
        try {
            action.run();
        } finally {
            saving.writeLock().unlock();
        }
    }

    /** What this copy has queued or running of one kind. */
    public Set<Long> mine(Kind kind) {
        return mine.keySet().stream().filter(item -> item.kind() == kind).map(Item::id).collect(Collectors.toSet());
    }

    /** Whether this copy has the work queued or running. */
    public boolean isMine(Kind kind, long id) {
        return mine.containsKey(new Item(kind, id));
    }

    private void run(Item item, Jobs jobs, Runnable job) {
        try {
            synchronized (jobs) {
                if (!stopping) {
                    job.run();
                }
            }
        } catch (RuntimeException e) {
            log.error("{} {} failed", item.kind(), item.id(), e);
        } finally {
            done(item);
        }
    }

    private void done(Item item) {
        mine.computeIfPresent(item, (key, jobs) -> --jobs.count == 0 ? null : jobs);
    }

    @Override
    public void start() {
        running = true;
    }

    /** Never interrupts: an interrupted AI call would be saved as failed, and the next copy would not pick it up. */
    @Override
    public void stop() {
        stopping = true;
        running = false;
        threads.shutdown();
        try {
            if (!threads.awaitTermination(finishIn.toMillis(), TimeUnit.MILLISECONDS)) {
                log.info("{} piece(s) of AI work are left for the next copy of the app", mine.size());
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    @Override
    public boolean isRunning() {
        return running;
    }

    /** Stops after the web server, because a request that is still running may start work. */
    @Override
    public int getPhase() {
        return WebServerGracefulShutdownLifecycle.SMART_LIFECYCLE_PHASE - 1;
    }
}
