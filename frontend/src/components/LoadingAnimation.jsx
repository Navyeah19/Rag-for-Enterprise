import { motion, useReducedMotion } from 'framer-motion';

const LoadingAnimation = ({ size = 'lg' }) => {
  const reduceMotion = useReducedMotion();
  const sizeClasses = {
    sm: 'w-16 h-16',
    md: 'w-24 h-24',
    lg: 'w-32 h-32',
  };

  return (
    <div className={`relative ${sizeClasses[size]} flex items-center justify-center`}>
      <motion.div
        className="querya-orb-halo absolute inset-0 rounded-full"
        animate={reduceMotion ? { opacity: 0.78 } : { scale: [1, 1.14, 1], opacity: [0.58, 0.92, 0.58] }}
        transition={{ duration: 4.2, repeat: reduceMotion ? 0 : Infinity, ease: 'easeInOut' }}
      />
      <motion.div
        className="querya-orb-core w-1/2 h-1/2 rounded-full"
        animate={reduceMotion ? { scale: 1 } : { scale: [1, 1.075, 1] }}
        transition={{ duration: 3.2, repeat: reduceMotion ? 0 : Infinity, ease: 'easeInOut' }}
      />
    </div>
  );
};

export default LoadingAnimation;
