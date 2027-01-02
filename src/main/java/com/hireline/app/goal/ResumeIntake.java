package com.hireline.app.goal;

import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;

import com.hireline.app.work.BackgroundWork;
import com.hireline.app.work.PickUpDroppedWork;
import com.hireline.core.goal.AiDraftStatus;
import com.hireline.core.goal.HiringGoal;
import com.hireline.core.port.GoalRepository;

/**
 * A restart while the AI was writing its questions leaves the goal in ASKING, and one while it was drafting the profile
 * leaves it in DRAFTING: do it again, in the background (design rule 5).
 */
@Component
class ResumeIntake {

    private final GoalRepository goals;
    private final AskIntakeQuestions intake;
    private final DraftRoleProfile drafter;
    private final BackgroundWork work;

    ResumeIntake(GoalRepository goals, AskIntakeQuestions intake, DraftRoleProfile drafter, BackgroundWork work) {
        this.work = work;
        this.goals = goals;
        this.intake = intake;
        this.drafter = drafter;
    }

    @EventListener(PickUpDroppedWork.Found.class)
    void afterRestart() {
        for (HiringGoal goal : goals.findAll()) {
            if (goal.aiDraftStatus() == AiDraftStatus.ASKING
                    && !work.isMine(BackgroundWork.Kind.INTAKE_QUESTION, goal.id())) {
                intake.askInBackground(goal.id());
            } else if (goal.aiDraftStatus() == AiDraftStatus.DRAFTING
                    && !work.isMine(BackgroundWork.Kind.PROFILE_DRAFT, goal.id())) {
                drafter.draftInBackground(goal.id());
            }
        }
    }
}
