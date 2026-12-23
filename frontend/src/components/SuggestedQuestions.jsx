import { motion } from 'framer-motion';
import { ArrowRight } from 'lucide-react';

const SuggestedQuestions = ({ questions, onSelect }) => {
  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 w-full max-w-[52rem]">
      {questions.map((question, i) => (
        <motion.button
          key={question}
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.3 + i * 0.1 }}
          whileHover={{ scale: 1.015, borderColor: 'rgb(var(--accent-rgb) / 0.42)' }}
          whileTap={{ scale: 0.98 }}
          onClick={() => onSelect(question)}
          className="flex items-center justify-between gap-3 p-4 sm:p-5 glass-card text-left text-[0.9375rem] text-secondary-text hover:text-white transition-colors group"
        >
          <span>{question}</span>
          <ArrowRight className="w-4 h-4 text-muted group-hover:text-primary transition-colors flex-shrink-0" />
        </motion.button>
      ))}
    </div>
  );
};

export default SuggestedQuestions;
