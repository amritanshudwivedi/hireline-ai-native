package com.hireline.app.work;

import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.ApplicationEventPublisher;
import org.springframework.context.event.EventListener;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import com.hireline.core.port.RunningCopies;

/**
 * Finds the moments when unfinished AI work can only be work that a stopped copy dropped: at startup, or, while another
 * copy still runs (a new version is taking over), as soon as that one is gone. Listeners of {@link Found} then finish the
 * work or mark it as failed, and leave alone what this copy has started itself ({@link BackgroundWork}).
 */
@Component
public class PickUpDroppedWork {

    /** No other copy is running, so unfinished work that isn't this copy's own was dropped. */
    public record Found() {
    }

    private final RunningCopies copies;
    private final BackgroundWork work;
    private final ApplicationEventPublisher events;
    private boolean ready;
    private boolean anotherMayHaveStopped = true; // the one before this one

    PickUpDroppedWork(RunningCopies copies, BackgroundWork work, ApplicationEventPublisher events) {
        this.copies = copies;
        this.work = work;
        this.events = events;
    }

    @EventListener(ApplicationReadyEvent.class)
    synchronized void onStartup() {
        ready = true;
        look();
    }

    /** When a pick-up fails halfway, the next look tries again. */
    @Scheduled(fixedDelayString = "${hireline.work.look-every:5s}")
    synchronized void look() {
        if (!ready) {
            return;
        }
        boolean alone = copies.ifAlone(() -> {
            if (anotherMayHaveStopped) {
                work.pickUp(() -> events.publishEvent(new Found()));
            }
        });
        anotherMayHaveStopped = !alone;
    }
}
