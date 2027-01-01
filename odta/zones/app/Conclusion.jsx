import {Heading} from '@astryxdesign/core/Heading';
import {Text} from '@astryxdesign/core/Text';
import {VStack} from '@astryxdesign/core/VStack';

/** The same one on every page, from the agent's signals and the entry rule. */
export function Conclusion({board}) {
  const {action, reason} = board.agent.conclusion;
  return (
    <div className="end">
      <VStack gap={1}>
        <Heading level={2}>Final conclusion: {action.toLowerCase()}</Heading>
        <Text as="p" display="block" textWrap="pretty">{reason}</Text>
      </VStack>
    </div>
  );
}
