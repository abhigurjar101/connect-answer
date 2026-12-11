import { Section } from "../records/kit";
import { HowItWorks, Lines, TermsTable, type FlowLane } from "../employees/HowItWorks";
import {
  samAlwaysStops,
  samBrain,
  samCampaignLevels,
  samCampaignStages,
  samMainStages,
  samNotBuilt,
  samReplyLevels,
  samSendLevels,
  stopsForPerson,
  type SamStage,
} from "./guide";

const boxes = (stages: SamStage[]) =>
  stages.map((stage) => ({ label: stage.label, who: `${stage.tab} tab`, person: stopsForPerson(stage), optional: stage.optional }));

/** The flowchart, made from the same stages as the tables below it. */
export const samLanes: FlowLane[] = [
  {
    title: "Every client: one list, one sequence",
    description: "What Sam does as soon as it is hired and set up.",
    stages: boxes(samMainStages),
  },
  {
    title: "Campaigns",
    description: "Several campaigns, each with its own people, emails, schedule and mailbox. Without a campaign, Sam works as above.",
    optional: true,
    stages: boxes(samCampaignStages),
  },
];

function Stages({ caption, stages }: { caption: string; stages: SamStage[] }) {
  return (
    <table className="ws-table hiw-table">
      <caption className="visually-hidden">{caption}</caption>
      <thead>
        <tr>
          <th scope="col">Stage</th>
          <th scope="col">What Sam does</th>
          <th scope="col">When a person is asked</th>
        </tr>
      </thead>
      <tbody>
        {stages.map((stage, index) => (
          <tr key={stage.label}>
            <th scope="row">
              {index + 1}. {stage.label}
              <small className="hiw-who"> ({stage.tab} tab)</small>
            </th>
            <td>{stage.does}</td>
            <td>{stage.person || "Not asked."}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** "How Sam works": Sam's flow, its campaigns and its limits. The words live in `guide.ts`.
 *  Open to everyone in the workspace, hired or not. */
export function SamGuidePage() {
  return (
    <HowItWorks
      name="Sam"
      sub="Outbound sales, from a list of leads to a hot lead for your team"
      back={{ to: "/app/sam", label: "Back to Sam" }}
      intro="Sam emails your leads from your own mailbox, reads the replies and hands the interested ones to your team."
      lanes={samLanes}
      flowNote={
        <>
          Each stage is written out in full under <a href="#sam-guide-stages">The stages</a>.
        </>
      }
      levels={samSendLevels}
      levelsDescription="Sending has three levels. In a campaign, each kind of reply has its own level too."
      levelsExtra={
        <div>
          <h3>Answering replies in a campaign</h3>
          <TermsTable caption="The levels for answering replies" head={["Level", "What it means"]} rows={samReplyLevels} />
        </div>
      }
      alwaysStops={samAlwaysStops}
      notBuilt={samNotBuilt}
      notBuiltDescription="What Sam does not do yet."
    >
      <div id="sam-guide-stages">
        <Section title="The stages" description="Every client's list and sequence first, then campaigns." pad={false}>
          <Stages caption="Every client: one list, one sequence" stages={samMainStages} />
          <h3 className="ad-card-pad hiw-lane-title">Campaigns</h3>
          <Stages caption="Campaigns" stages={samCampaignStages} />
        </Section>
      </div>

      <Section title="Three kinds of campaign" description="Each campaign is one of these. All of them go through the same checkpoints and the same launch.">
        <TermsTable caption="The kinds of campaign" head={["Kind", "What it means"]} rows={samCampaignLevels} />
      </Section>

      <Section title="The Brain" description="What Sam knows about your business, and the only thing it may say.">
        <Lines label="How the Brain works" lines={samBrain} />
      </Section>
    </HowItWorks>
  );
}
