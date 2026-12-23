#ifndef RC3DS_SOUND_CTR_H
#define RC3DS_SOUND_CTR_H

/* Forgets the buffers that ended, before the game may use their memory again. */
void ctr_sound_frame(void);

/* The game's memory went back: its channels play again what they had queued then. No other
   thread runs meanwhile. */
void ctr_sound_go_back(void);

#endif
