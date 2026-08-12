# K619 Perfect Overlay

Este aplicativo mantém todas as teclas do Redragon Horus K619 acesas com uma
onda RGB contínua e bem fraca. Quando o teclado fica sem uso, gotas RGB descem
verticalmente pelas colunas. Ao pressionar uma tecla, a reação radial brilhante
continua funcionando normalmente e a chuva retorna depois de um curto repouso.

## Como usar

1. Feche completamente o software oficial **Redragon K619-RGB**. Confira também
   se ele não ficou aberto ao lado do relógio do Windows.
2. Execute `K619-Perfect-Overlay.exe`.
3. O aplicativo ficará no ícone da bandeja do Windows, sem abrir uma janela.
4. Clique com o botão direito no ícone para alternar entre **Chuva RGB**,
   **Visualizador de áudio** e **Áudio direcional (jogos)**, pausar as reações
   ou selecionar **Sair e restaurar Perfeito**. A opção visual escolhida fica
   salva para a próxima execução.

O programa lê e guarda o perfil atual do teclado antes de assumir a iluminação.
Ao sair normalmente, o perfil original é restaurado automaticamente.

## Ajustar intensidade e velocidade

Depois da primeira execução, feche o aplicativo e edite:

`%LOCALAPPDATA%\K619PerfectOverlay\config.json`

- `base_intensity`: intensidade da iluminação permanente. O padrão é `18`.
- `reaction_intensity`: brilho máximo da reação. O padrão é `255`.
- `idle_wave_enabled`: ativa ou desativa a onda fraca contínua.
- `idle_wave_speed`: velocidade da onda que funciona durante a espera. O padrão é `0.28`.
- `idle_wave_length_columns`: distância entre as cristas da onda-base.
- `idle_wave_contrast`: diferença de luminosidade entre a crista e o vale.
- `idle_rain_enabled`: ativa ou desativa a Chuva RGB durante o repouso.
- `idle_rain_delay_ms`: tempo sem digitação antes de a chuva começar. O padrão é `1100` ms.
- `idle_rain_speed_rows_per_second`: velocidade vertical das gotas.
- `idle_rain_drop_count`: quantidade de trajetórias de gotas espalhadas pelo teclado.
- `idle_rain_trail_rows`: comprimento do rastro luminoso de cada gota.
- `idle_rain_width_columns`: largura horizontal das gotas.
- `idle_rain_intensity`: brilho máximo das gotas. O padrão é `150`.
- `idle_rain_gap_rows`: espaço escuro entre uma queda e a próxima.
- `idle_rain_hue_speed`: velocidade da mudança de cor das gotas.
- `audio_visualizer_band_count`: quantidade de faixas de frequência distribuídas nas colunas.
- `audio_visualizer_intensity`: brilho máximo das colunas do visualizador.
- `audio_visualizer_sensitivity`: sensibilidade ao volume do computador.
- `audio_visualizer_floor_db`: nível em dB tratado como silêncio.
- `audio_visualizer_ceiling_db`: nível em dB tratado como altura máxima.
- `audio_visualizer_noise_gate_db`: remove ruído fraco antes de desenhar as colunas.
- `audio_visualizer_bass_equalization_db`: atenuação visual dos graves à esquerda. O padrão é `-10` dB.
- `audio_visualizer_treble_equalization_db`: reforço visual dos agudos à direita. O padrão é `+14` dB.
- `audio_visualizer_min_frequency`: menor frequência analisada.
- `audio_visualizer_max_frequency`: maior frequência analisada.
- `audio_visualizer_attack`: rapidez com que as colunas sobem.
- `audio_visualizer_release`: rapidez com que as colunas descem.
- `directional_audio_intensity`: brilho máximo dos pulsos direcionais.
- `directional_audio_left_color`: cor RGB do lado esquerdo. O padrão é azul.
- `directional_audio_right_color`: cor RGB do lado direito. O padrão é vermelho.
- `directional_audio_side_reach`: quanto cada lado avança em direção ao centro.
- `directional_audio_floor_db`: volume mínimo reconhecido como som direcional.
- `directional_audio_ceiling_db`: volume tratado como pulso direcional máximo.
- `directional_audio_sensitivity`: sensibilidade aos sons do jogo.
- `directional_audio_attack`: velocidade com que o lado correto acende.
- `directional_audio_release`: velocidade com que o pulso apaga.
- `standby_led_off_enabled`: ativa o desligamento automático dos LEDs.
- `standby_led_off_minutes`: tempo sem teclado ou áudio antes de apagar. O padrão é `3` minutos.
- `standby_audio_threshold`: volume mínimo que impede a entrada em standby.
- `effect_duration_ms`: duração da onda em milissegundos.
- `wave_speed_columns_per_second`: velocidade horizontal da onda.
- `recent_key_enabled`: mantém destacadas as teclas digitadas recentemente.
- `recent_key_duration_ms`: tempo total do destaque; o padrão é `5000` ms.
- `recent_key_transition_ms`: duração da transição suave de volta ao efeito normal.
- `recent_key_intensity`: brilho do indicador de tecla recente.
- `recent_key_color`: cor RGB usada no indicador; o padrão é branco.
- `wave_width_columns`: largura da faixa iluminada.
- `key_hold_repeat_enabled`: repete a reação enquanto uma tecla permanece pressionada.
- `key_hold_repeat_delay_ms`: espera antes da primeira repetição. O padrão é `350` ms.
- `key_hold_repeat_interval_ms`: intervalo entre as repetições. O padrão é `350` ms.
- `codex_notification_enabled`: ativa os flashes ao terminar uma resposta do Codex.
- `codex_notification_flashes`: quantidade de flashes. O padrão é `3`.
- `codex_notification_on_ms`: duração de cada flash aceso.
- `codex_notification_off_ms`: intervalo entre os flashes.
- `codex_notification_color`: cor RGB dos flashes. O padrão é branco.
- `codex_thinking_enabled`: ativa o carregamento vermelho enquanto o Codex trabalha.
- `codex_thinking_step_ms`: velocidade do carregamento de `Esc` até `Pause`.
- `codex_thinking_fill_color`: cor das teclas já preenchidas no carregamento.
- `codex_thinking_head_color`: cor da tecla que representa a frente do carregamento.
- `fps`: fluidez, entre 10 e 60 quadros por segundo.

## Recuperação

Se o aplicativo for encerrado à força, execute-o novamente: ele restaura primeiro
o perfil guardado e então inicia uma nova sessão. Para somente restaurar e sair,
execute `Restaurar-perfil-K619.cmd`.

Se o Windows suspender ou reiniciar momentaneamente o dispositivo USB, o
controlador mantém o processo ativo, reabre os três canais HID e reaplica o modo
RGB automaticamente. As tentativas continuam até o teclado voltar, sem exigir
que o aplicativo seja encerrado manualmente.

O controlador usa o mesmo canal RGB volátil empregado pelo modo de música do
driver oficial. Ele não lê, grava nem modifica o firmware do teclado.

O Visualizador de áudio usa o loopback WASAPI do dispositivo de saída padrão
do Windows. Ele analisa somente intensidade e frequências do som reproduzido;
não usa o microfone e não salva nenhuma gravação.

No modo **Áudio direcional (jogos)**, os canais frontais, laterais e traseiros
esquerdos pulsam em azul no lado esquerdo do teclado; os canais direitos pulsam
em vermelho no lado direito. Sons centrais acendem os dois lados. Para preservar
a direção, o jogo deve estar configurado para saída estéreo, 5.1 ou 7.1.

Depois de três minutos sem teclado, som relevante ou atividade do Codex, todos
os LEDs se apagam. Qualquer tecla, novo som, resposta do Codex ou troca de modo
acorda a iluminação imediatamente.

Ao entrar em standby, o quadro preto é enviado somente uma vez e o tráfego RGB
fica suspenso até o próximo evento. Isso evita manter o canal HID ocupado durante
horas e reduz o risco de o firmware USB parar de aceitar relatórios.

A captura das teclas usa o recurso Raw Input nativo do Windows em modo de
segundo plano. Isso melhora o funcionamento em jogos, tela cheia e aplicativos
que não repassam as teclas para os ganchos globais tradicionais. O controlador
somente lê os eventos: ele não bloqueia, altera ou injeta comandos no jogo.

Ao enviar uma mensagem ao Codex, a fileira de `Esc` até `Pause` — incluindo
`PrtSc` e `ScrLk` — funciona como uma barra de carregamento vermelha. As demais
teclas continuam com a animação RGB normal. Quando a resposta termina, o
carregamento para e ocorrem os três flashes de conclusão.

O início de um turno é detectado por um observador local e somente leitura dos
eventos do Codex. Ele utiliza apenas o identificador do turno e não lê o texto
das mensagens, respostas ou transcrições.

A posição das animações é calculada pelas coordenadas físicas das 106 teclas no
driver Redragon, incluindo `Ç`, `/ ? °` e `\ |` ao lado do Shift esquerdo do
layout brasileiro ABNT2.
