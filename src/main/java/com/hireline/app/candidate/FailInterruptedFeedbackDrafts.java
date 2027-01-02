package com.hireline.app.candidate;

import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;

import com.hireline.app.work.BackgroundWork;
import com.hireline.app.work.PickUpDroppedWork;
import com.hireline.core.port.RejectionFeedbackDrafts;

/**
 * A restart while the AI was drafting rejection feedback: mark it FAILED, so the form shows "Draft again" (the
 * recruiter is on the page and asks again; drafting it again unasked would only spend money).
 */
@Component
class FailInterruptedFeedbackDrafts {

    private final RejectionFeedbackDrafts drafts;
    private final BackgroundWork work;

    FailInterruptedFeedbackDrafts(RejectionFeedbackDrafts drafts, BackgroundWork work) {
        this.work = work;
        this.drafts = drafts;
    }

    @EventListener(PickUpDroppedWork.Found.class)
    void afterRestart() {
        drafts.failInterrupted(work.mine(BackgroundWork.Kind.REJECTION_FEEDBACK));
    }
}
